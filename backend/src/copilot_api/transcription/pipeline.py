"""One transcription job end to end, inside the worker process.

probe → validate → normalize (16 kHz mono FLAC) → chunked transcription → merge → diarization
→ minutes (+ grounding). Temporary files live in a private job directory that is always
removed. Diarization or minutes failures degrade the result (with a warning) instead of
throwing away a finished transcript; cancellation stops at the next check.
"""

import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from copilot_api.transcription.audio import AudioFormat, UploadLimits
from copilot_api.transcription.chunking import merge_chunks, plan_chunks
from copilot_api.transcription.diarization import SpeakerDiarizer, assign_speakers
from copilot_api.transcription.media import MediaInfo, MediaTools
from copilot_api.transcription.minutes import (
    MeetingMinutes,
    MinutesContext,
    MinutesExtractor,
    ground_minutes,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    NoAudioError,
    Transcript,
    TranscriptionError,
    TranscriptionProvider,
    TranscriptionRequest,
    TranscriptionTooLongError,
)
from copilot_api.transcription.schemas import ProcessingStage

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


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    audio_path: Path  # stored upload, already validated by content (audio.validate_upload)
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
        config: PipelineConfig | None = None,
    ) -> None:
        self.provider = provider
        self.media = media
        self.work_root = work_root
        self.diarizer = diarizer
        self.extractor = extractor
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
            normalized = await self.media.normalize(
                job.audio_path, work / "normalized.flac", cancel
            )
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
            if self.extractor is not None:
                started = time.monotonic()
                tracker.report(ProcessingStage.EXTRACTING_MINUTES)
                cancel.raise_if_cancelled()
                try:
                    extracted = await self.extractor.extract(
                        transcript, MinutesContext(meeting_date=job.meeting_date, title=job.title)
                    )
                    minutes = ground_minutes(extracted, transcript)
                except TranscriptionError as error:
                    if error.code == "cancelled":
                        raise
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
            )
        finally:
            if not self.config.keep_work_dir:
                shutil.rmtree(work, ignore_errors=True)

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


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
