"""One transcription job end to end, inside the worker process.

probe → validate → normalize (16 kHz mono FLAC) → chunked transcription → merge → diarization
→ minutes (+ grounding). Temporary files live in a private job directory that is always
removed (and directories orphaned by a killed worker are swept on start). Diarization or
minutes failures degrade the result (with a warning) instead of throwing away a finished
transcript; cancellation stops at the next check.

Resource bounds: free disk is checked before normalization (normalized FLAC + one chunk +
reserve), ffmpeg output is capped by duration and size, and the duration is re-checked on the
normalized file because container metadata of the upload is untrusted.
"""

import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from copilot_api.infrastructure.gigachat.errors import GigaChatError
from copilot_api.transcription.audio import AudioFormat, UploadLimits
from copilot_api.transcription.chunking import merge_chunks, plan_chunks
from copilot_api.transcription.diarization import SpeakerDiarizer, assign_speakers
from copilot_api.transcription.gigachat_minutes import GigaChatMinutesExtractor, MinutesBudgetError
from copilot_api.transcription.media import PCM_BYTES_PER_SECOND, MediaInfo, MediaTools
from copilot_api.transcription.minutes import (
    MeetingMinutes,
    MinutesContext,
    MinutesExtractor,
    ground_minutes_with_report,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    InsufficientStorageError,
    NoAudioError,
    Transcript,
    TranscriptionError,
    TranscriptionProvider,
    TranscriptionRequest,
    TranscriptionTooLongError,
)
from copilot_api.transcription.schemas import ProcessingStage

logger = logging.getLogger(__name__)

StageProgress = Callable[[ProcessingStage, int], None]  # stage, overall percent 0..100

# Share of overall progress per stage; transcription dominates the time.
_WEIGHTS = (
    (ProcessingStage.PROBING, 2),
    (ProcessingStage.TRANSCODING, 8),
    (ProcessingStage.TRANSCRIBING, 70),
    (ProcessingStage.DIARIZING, 12),
    (ProcessingStage.EXTRACTING_MINUTES, 8),
)


@dataclass(frozen=True)
class PipelineConfig:
    limits: UploadLimits = field(default_factory=UploadLimits)
    chunk_ms: int = 10 * 60 * 1000
    overlap_ms: int = 2_000
    keep_work_dir: bool = False  # debugging only
    min_free_disk_mb: int = 256  # kept free on the work volume on top of the job's own files

    def required_disk_bytes(self, duration_ms: int) -> int:
        """Worst case for one job: normalized FLAC (≤ PCM size) + one chunk + reserve."""
        audio_seconds = (duration_ms + self.chunk_ms + 2 * self.overlap_ms) / 1000
        return int(audio_seconds * PCM_BYTES_PER_SECOND) + self.min_free_disk_mb * 1024 * 1024


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    audio_path: Path  # stored upload, already validated by content (audio.validate_upload)
    organization_id: UUID | None = None
    owner_id: UUID | None = None
    language: str = "ru"
    diarize: bool = True
    expected_speakers: int | None = None
    vocabulary: tuple[str, ...] = ()
    meeting_date: date | None = None
    title: str | None = None


@dataclass(frozen=True)
class PipelineResult:
    transcript: Transcript
    minutes: MeetingMinutes | None
    media: MediaInfo
    chunks: int
    warnings: tuple[str, ...]
    timings_ms: dict[str, int]
    minutes_provider: str = "mock-rules"


class _Progress:
    def __init__(self, callback: StageProgress | None) -> None:
        self.callback = callback
        self.offsets: dict[ProcessingStage, tuple[int, int]] = {}
        done = 0
        for stage, weight in _WEIGHTS:
            self.offsets[stage] = (done, weight)
            done += weight

    def report(self, stage: ProcessingStage, fraction: float = 0.0) -> None:
        if self.callback is None:
            return
        start, weight = self.offsets.get(stage, (100, 0))
        self.callback(stage, min(99, int(start + weight * max(0.0, min(1.0, fraction)))))


class TranscriptionPipeline:
    def __init__(
        self,
        provider: TranscriptionProvider,
        media: MediaTools,
        *,
        work_root: Path,
        diarizer: SpeakerDiarizer | None = None,
        extractor: MinutesExtractor | None = None,
        extractor_factory: Callable[[JobSpec], MinutesExtractor] | None = None,
        resources: tuple[Any, ...] = (),
        config: PipelineConfig | None = None,
    ) -> None:
        self.provider = provider
        self.media = media
        self.work_root = work_root
        self.diarizer = diarizer
        self.extractor = extractor
        self.extractor_factory = extractor_factory
        self.resources = resources
        self.config = config or PipelineConfig()

    async def run(
        self,
        job: JobSpec,
        *,
        cancel: CancellationToken | None = None,
        progress: StageProgress | None = None,
    ) -> PipelineResult:
        cancel = cancel or CancellationToken()
        tracker = _Progress(progress)
        timings: dict[str, int] = {}
        warnings: list[str] = []
        self.work_root.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="job-", dir=self.work_root))
        try:
            started = time.monotonic()
            tracker.report(ProcessingStage.PROBING)
            info = await self.media.probe(job.audio_path, cancel)
            if info.duration_ms <= 0:
                raise NoAudioError("The recording contains no audio.")
            if info.duration_seconds > self.config.limits.max_duration_seconds:
                raise TranscriptionTooLongError("The recording exceeds the duration limit.")
            timings["probe"] = _elapsed(started)

            started = time.monotonic()
            tracker.report(ProcessingStage.TRANSCODING)
            self._ensure_disk(work, info.duration_ms)
            max_seconds = self.config.limits.max_duration_seconds
            normalized = await self.media.normalize(
                job.audio_path, work / "normalized.flac", cancel, max_seconds=max_seconds
            )
            # The upload's header may lie about its length; trust only what ffmpeg wrote.
            info = replace(
                info, duration_seconds=(await self.media.probe(normalized, cancel)).duration_seconds
            )
            if info.duration_seconds > max_seconds:
                raise TranscriptionTooLongError("The recording exceeds the duration limit.")
            timings["normalize"] = _elapsed(started)

            started = time.monotonic()
            transcript, chunks = await self._transcribe(
                job, normalized, info, work, cancel, tracker
            )
            timings["transcribe"] = _elapsed(started)

            if job.diarize and self.diarizer is not None and not transcript.diarized:
                started = time.monotonic()
                tracker.report(ProcessingStage.DIARIZING)
                try:
                    turns = await self.diarizer.diarize(
                        normalized,
                        duration_ms=transcript.duration_ms,
                        expected_speakers=job.expected_speakers,
                        cancel=cancel,
                    )
                    transcript = assign_speakers(transcript, turns)
                except TranscriptionError as error:
                    if error.code == "cancelled":
                        raise
                    warnings.append("diarization_failed")
                timings["diarize"] = _elapsed(started)
            elif job.diarize and not transcript.diarized:
                warnings.append("diarization_unavailable")

            minutes = None
            extractor = self.extractor or (
                self.extractor_factory(job) if self.extractor_factory is not None else None
            )
            if extractor is not None:
                started = time.monotonic()
                tracker.report(ProcessingStage.EXTRACTING_MINUTES)
                cancel.raise_if_cancelled()
                try:
                    extracted = await extractor.extract(
                        transcript, MinutesContext(meeting_date=job.meeting_date, title=job.title)
                    )
                    minutes, report = ground_minutes_with_report(
                        extracted,
                        transcript,
                        MinutesContext(meeting_date=job.meeting_date, title=job.title),
                    )
                    warnings.extend(report.warnings())
                except MinutesBudgetError:
                    warnings.append("minutes_ai_limit")
                except TranscriptionError as error:
                    if error.code == "cancelled":
                        raise
                    warnings.append("minutes_failed")
                except GigaChatError:
                    warnings.append("minutes_failed")
                except ValueError:  # invalid structured output from the model
                    warnings.append("minutes_invalid")
                timings["minutes"] = _elapsed(started)

            cancel.raise_if_cancelled()
            if progress is not None:
                progress(ProcessingStage.DONE, 100)
            all_warnings = tuple(dict.fromkeys([*transcript.warnings, *warnings]))
            return PipelineResult(
                transcript=transcript,
                minutes=minutes,
                media=info,
                chunks=chunks,
                warnings=all_warnings,
                timings_ms=timings,
                minutes_provider="gigachat"
                if isinstance(extractor, GigaChatMinutesExtractor)
                else "mock-rules",
            )
        finally:
            if not self.config.keep_work_dir:
                shutil.rmtree(work, ignore_errors=True)

    async def aclose(self) -> None:
        for resource in self.resources:
            close = getattr(resource, "aclose", None)
            if close is not None:
                await close()

    def _ensure_disk(self, work: Path, duration_ms: int) -> None:
        try:
            free = shutil.disk_usage(work).free
        except OSError as error:
            raise InsufficientStorageError("The work directory is not accessible.") from error
        if free < self.config.required_disk_bytes(duration_ms):
            raise InsufficientStorageError("Not enough free disk space for this recording.")

    async def _transcribe(
        self,
        job: JobSpec,
        normalized: Path,
        info: MediaInfo,
        work: Path,
        cancel: CancellationToken,
        tracker: _Progress,
    ) -> tuple[Transcript, int]:
        plans = plan_chunks(info.duration_ms, self.config.chunk_ms, self.config.overlap_ms)
        transcripts: list[Transcript] = []
        for plan in plans:
            cancel.raise_if_cancelled()
            if len(plans) == 1:
                path = normalized
            else:
                path = await self.media.cut(
                    normalized,
                    work / f"chunk-{plan.index:04d}.flac",
                    plan.start_ms,
                    plan.end_ms,
                    cancel,
                )

            def on_progress(fraction: float, index: int = plan.index) -> None:
                tracker.report(ProcessingStage.TRANSCRIBING, (index + fraction) / len(plans))

            transcripts.append(
                await self.provider.transcribe(
                    TranscriptionRequest(
                        audio_path=path,
                        audio_format=AudioFormat.FLAC,
                        language=job.language,
                        diarize=job.diarize,
                        expected_speakers=job.expected_speakers,
                        vocabulary=job.vocabulary,
                        duration_ms=plan.duration_ms,
                    ),
                    cancel=cancel,
                    progress=on_progress,
                )
            )
            if path != normalized:
                path.unlink(missing_ok=True)  # keep disk usage at one chunk at a time
            on_progress(1.0)
        merged = merge_chunks(
            plans, transcripts, duration_ms=info.duration_ms, language=job.language
        )
        return merged, len(plans)


def sweep_stale_work_dirs(work_root: Path, older_than_seconds: float) -> int:
    """Remove `job-*` directories left by a worker that was killed (OOM, SIGKILL, power loss).

    Call on worker start with a threshold above the job timeout, so a directory of a job that
    another worker is still running on the same volume is never touched.
    """
    if not work_root.is_dir() or work_root.is_symlink() or work_root.is_junction():
        return 0
    cutoff = time.time() - older_than_seconds
    removed = 0
    for entry in work_root.iterdir():
        try:
            if (
                entry.name.startswith("job-")
                and entry.is_dir()
                and not entry.is_symlink()
                and not entry.is_junction()
                and entry.stat().st_mtime < cutoff
            ):
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    if removed:
        logger.info("Removed %d stale transcription work directories", removed)
    return removed


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
