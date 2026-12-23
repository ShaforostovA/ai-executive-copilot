"""Worker runtime (RC8.2): pipeline factory, subprocess isolation, the queue service loop.

Hard stop. faster-whisper decodes inside native code and cannot be interrupted between two
segments, so a cooperative CancellationToken alone cannot promise a timely stop. With
`isolation="subprocess"` (default) every job runs in a child process in its own session; on
cancel, lease loss, timeout or shutdown the parent kills the whole process group (ffmpeg
included) with SIGKILL and removes the job's work directory. The parent only talks to
PostgreSQL and the pipe, so it stays responsive. This is the watchdog: Docker's healthcheck
alone does not restart an unhealthy container, so it is not relied upon for hung jobs; the
container `restart` policy only covers a crashed parent.
"""

import asyncio
import contextlib
import logging
import multiprocessing
import os
import shutil
import signal
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.core.config import Settings
from copilot_api.transcription.diarization import MockDiarizer
from copilot_api.transcription.media import MediaTimeoutError, MediaTools
from copilot_api.transcription.minutes import MockMinutesExtractor
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.pipeline import (
    JobSpec,
    PipelineConfig,
    PipelineResult,
    TranscriptionPipeline,
    sweep_stale_work_dirs,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    InsufficientStorageError,
    NoAudioError,
    TranscriptionCancelledError,
    TranscriptionError,
    TranscriptionRejectedError,
    TranscriptionTooLongError,
    TranscriptionUnavailableError,
)
from copilot_api.transcription.schemas import ProcessingStage
from copilot_api.transcription.settings import TranscriptionSettings
from copilot_api.transcription.whisper import FasterWhisperProvider, WhisperConfig

logger = logging.getLogger(__name__)

StageProgress = Callable[[ProcessingStage, int], None]

_ERRORS: dict[str, type[TranscriptionError]] = {
    "engine_unavailable": TranscriptionUnavailableError,
    "insufficient_storage": InsufficientStorageError,
    "unsupported_format": TranscriptionRejectedError,
    "too_long": TranscriptionTooLongError,
    "no_audio": NoAudioError,
    "media_timeout": MediaTimeoutError,
    "cancelled": TranscriptionCancelledError,
}


class WorkerCrashedError(TranscriptionUnavailableError):
    """The job's child process died without a result (OOM kill, segfault). Retried."""

    code = "worker_crashed"


def build_provider(settings: TranscriptionSettings) -> Any:
    if settings.provider == "speechkit":
        from copilot_api.transcription.speechkit import SpeechKit

        return SpeechKit(settings)
    if settings.provider == "mock":
        return MockTranscriptionProvider()
    if settings.provider == "faster_whisper":
        return FasterWhisperProvider(
            WhisperConfig(
                model=settings.whisper_model,
                model_dir=settings.whisper_model_dir,
                model_path=settings.whisper_model_path,
                device=settings.whisper_device,
                beam_size=settings.whisper_beam_size,
                vad_filter=settings.whisper_vad_filter,
                allow_download=settings.whisper_allow_download,
                allow_slow_cpu=settings.whisper_allow_slow_cpu,
                reserve_mb=settings.whisper_reserve_mb,
            )
        )
    raise ValueError("Transcription is disabled.")


def build_pipeline(
    settings: TranscriptionSettings,
    work_root: Path,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    core_settings: Settings | None = None,
    include_actions: bool = True,
) -> TranscriptionPipeline:
    extractor = MockMinutesExtractor() if settings.minutes_extractor == "mock" else None
    extractor_factory = None
    resources: tuple[Any, ...] = ()
    if settings.minutes_extractor == "gigachat":
        from copilot_api.infrastructure.database.engine import (
            create_database_engine,
            create_session_factory,
        )
        from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
        from copilot_api.transcription.gigachat_minutes import (
            GigaChatMinutesExtractor,
            gigachat_completion,
            owner_budget,
        )

        core = core_settings or Settings()
        if not core.gigachat_enabled:
            raise ValueError("GigaChat minutes require COPILOT_GIGACHAT_ENABLED=true.")
        owned_engine = None
        if session_factory is None:
            owned_engine = create_database_engine(core)
            session_factory = create_session_factory(owned_engine)
        provider = GigaChatProvider(core)
        resources = (provider, owned_engine) if owned_engine is not None else (provider,)

        def extractor_factory(job: JobSpec) -> GigaChatMinutesExtractor:
            if job.organization_id is None or job.owner_id is None:
                raise ValueError("GigaChat minutes require an owner-scoped queued job.")
            return GigaChatMinutesExtractor(
                gigachat_completion(provider, job.organization_id, job.owner_id),
                owner_budget(
                    session_factory,
                    job.organization_id,
                    job.owner_id,
                    core.gigachat_requests_per_minute,
                    core.gigachat_daily_request_limit,
                ),
                max_chunk_chars=settings.minutes_max_chunk_chars,
                max_chunks=settings.minutes_max_chunks,
                include_actions=include_actions,
            )

    return TranscriptionPipeline(
        build_provider(settings),
        MediaTools(
            settings.ffmpeg_path,
            settings.ffprobe_path,
            timeout_seconds=settings.media_timeout_seconds,
        ),
        work_root=work_root,
        diarizer=MockDiarizer() if settings.diarization == "mock" else None,
        extractor=extractor,
        extractor_factory=extractor_factory,
        resources=resources,
        config=PipelineConfig(
            limits=settings.limits(),
            chunk_ms=settings.chunk_minutes * 60_000,
            overlap_ms=settings.chunk_overlap_seconds * 1000,
        ),
    )


# --- subprocess isolation ------------------------------------------------------------------


def _child_main(settings_json: str, job: JobSpec, work_root: str, conn: Any) -> None:
    """Runs in a fresh interpreter (spawn): own session, so killpg reaches ffmpeg too."""
    if os.name == "posix":
        os.setsid()
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the parent decides when to stop
    settings = TranscriptionSettings.model_validate_json(settings_json)

    def report(stage: ProcessingStage, percent: int) -> None:
        with contextlib.suppress(OSError):
            conn.send(("progress", stage.value, percent))

    async def run_child() -> PipelineResult:
        pipeline = None
        try:
            core = Settings()
            if core.deployment_profile == "legacy":
                if settings.provider == "speechkit":
                    raise TranscriptionRejectedError()
                pipeline = build_pipeline(settings, Path(work_root))
                return await pipeline.run(job, progress=report)
            from fastapi import HTTPException

            from copilot_api.infrastructure.database.engine import (
                create_database_engine,
                create_session_factory,
            )
            from copilot_api.services.control import permit

            engine = create_database_engine(core)
            factory = create_session_factory(engine)
            try:
                async with permit(factory, core, job.owner_id, "speech") as allowed:
                    effective = settings
                    if settings.minutes_extractor == "gigachat" and "minutes" not in allowed:
                        effective = settings.model_copy(update={"minutes_extractor": "none"})
                    pipeline = build_pipeline(
                        effective, Path(work_root), include_actions="actions" in allowed
                    )
                    if settings.provider == "speechkit":
                        pipeline.provider.factory = factory
                        pipeline.provider.job = job
                    return await pipeline.run(job, progress=report)
            except HTTPException as error:
                raise TranscriptionUnavailableError() from error
            finally:
                await engine.dispose()
        finally:
            if pipeline is not None:
                await pipeline.aclose()

    try:
        result = asyncio.run(run_child())
        conn.send(("result", result))
    except TranscriptionError as error:
        conn.send(("error", error.code, type(error).__name__))
    except Exception as error:  # noqa: BLE001 - reported as a type name only
        conn.send(("error", "unknown", type(error).__name__))
    finally:
        conn.close()


class SubprocessPipeline:
    """Same `run()` contract as TranscriptionPipeline, executed in a killable child."""

    def __init__(
        self, settings: TranscriptionSettings, work_root: Path, poll_seconds: float = 0.2
    ) -> None:
        self.settings = settings
        self.work_root = work_root
        self.poll_seconds = poll_seconds
        self.context = multiprocessing.get_context("spawn")

    async def run(
        self,
        job: JobSpec,
        *,
        cancel: CancellationToken | None = None,
        progress: StageProgress | None = None,
    ) -> PipelineResult:
        cancel = cancel or CancellationToken()
        run_dir = self.work_root / f"run-{uuid4().hex}"
        run_dir.mkdir(parents=True, mode=0o700)
        receiver, sender = self.context.Pipe(duplex=False)
        process = self.context.Process(
            target=_child_main,
            args=(self.settings.model_dump_json(), job, str(run_dir), sender),
            daemon=True,
        )
        process.start()
        sender.close()
        outcome: tuple[Any, ...] | None = None
        closed = False
        try:
            while outcome is None and not closed:
                if cancel.cancelled:
                    raise TranscriptionCancelledError(cancel.reason or "cancelled")
                while outcome is None and _poll(receiver):
                    try:
                        message = receiver.recv()
                    except (EOFError, OSError):  # the child exited (or was killed)
                        closed = True
                        break
                    if message[0] == "progress" and progress is not None:
                        progress(ProcessingStage(message[1]), int(message[2]))
                    elif message[0] in ("result", "error"):
                        outcome = message
                if outcome is None and not closed and not process.is_alive():
                    closed = not _poll(receiver)
                if outcome is None and not closed:
                    await asyncio.sleep(self.poll_seconds)
        except BaseException:
            _kill(process)
            raise
        finally:
            await asyncio.to_thread(process.join, 10)
            if process.is_alive():
                _kill(process)
            receiver.close()
            shutil.rmtree(run_dir, ignore_errors=True)
        if outcome is None:
            raise WorkerCrashedError("The transcription process exited without a result.")
        if outcome[0] == "result":
            return outcome[1]
        error_class = _ERRORS.get(outcome[1], TranscriptionRejectedError)
        error = error_class(f"The transcription failed ({outcome[2]}).")
        if outcome[1] not in _ERRORS:
            error.code = outcome[1] if outcome[1] != "unknown" else "unknown"
        raise error


def _poll(receiver: Any) -> bool:
    try:
        return receiver.poll()
    except (EOFError, OSError):
        return False


def _kill(process: Any) -> None:
    if process.pid is None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:  # pragma: no cover
            process.kill()
    with contextlib.suppress(Exception):
        process.join(5)


# --- service loop ------------------------------------------------------------------------------


@dataclass
class ServiceConfig:
    maintenance_interval_seconds: float = 600
    heartbeat_file: Path | None = None


def worker_id() -> str:
    return f"{socket.gethostname()[:32]}:{os.getpid()}:{uuid4().hex[:8]}"


async def run_service(
    worker: Any,
    stop: asyncio.Event,
    *,
    maintenance: Callable[[], Any] | None,
    config: ServiceConfig,
    idle_seconds: float,
    work_root: Path,
    job_timeout_seconds: float,
) -> None:
    """One job at a time; maintenance between jobs; heartbeat file for container probes."""
    sweep_stale_work_dirs(work_root, older_than_seconds=job_timeout_seconds * 2)
    for stale in work_root.glob("run-*") if work_root.is_dir() else ():
        if stale.is_dir() and time.time() - stale.stat().st_mtime > job_timeout_seconds * 2:
            shutil.rmtree(stale, ignore_errors=True)

    async def cancel_on_stop() -> None:
        await stop.wait()
        if worker.current is not None:
            worker.current.cancel("shutdown")

    stopper = asyncio.create_task(cancel_on_stop())
    last_maintenance = 0.0
    try:
        while not stop.is_set():
            _touch(config.heartbeat_file)
            if maintenance is not None and (
                time.monotonic() - last_maintenance >= config.maintenance_interval_seconds
            ):
                last_maintenance = time.monotonic()
                try:
                    await maintenance()
                except Exception as error:  # noqa: BLE001
                    logger.warning("Transcription maintenance failed: %s", type(error).__name__)
            outcome = await worker.run_once()
            if outcome is None:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=idle_seconds)
    finally:
        stopper.cancel()
        await asyncio.gather(stopper, return_exceptions=True)


def _touch(path: Path | None) -> None:
    if path is None:
        return
    with contextlib.suppress(OSError):
        path.touch()


def maintenance_ages(settings: TranscriptionSettings) -> tuple[timedelta, timedelta]:
    return (
        timedelta(hours=settings.upload_abandon_hours),
        timedelta(minutes=settings.upload_stale_minutes * 2),
    )
