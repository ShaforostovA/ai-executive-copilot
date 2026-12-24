"""Transcription worker CLI (never imported by the FastAPI application).

    python -m copilot_api.transcription hardware
    python -m copilot_api.transcription transcribe FILE [--provider mock|faster_whisper]
        [--language ru] [--meeting-date 2026-12-10] [--no-diarize] [--no-minutes]

    python -m copilot_api.transcription worker        # RC8.2: PostgreSQL queue consumer
    python -m copilot_api.transcription maintenance   # one retention pass (cron / manual)

`transcribe` runs one synthetic or permitted test file through the full pipeline locally and
prints JSON (transcript + minutes). It is the smoke test for a worker image or an external
compute node. `worker` consumes the PostgreSQL queue (one job at a time, each in a killable
child process) and runs the retention maintenance between jobs.
"""

import argparse
import asyncio
import json
import signal
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

from copilot_api.transcription.audio import AudioValidationError, validate_upload
from copilot_api.transcription.diarization import MockDiarizer
from copilot_api.transcription.hardware import (
    MODEL_REQUIREMENTS,
    detect_hardware,
    plan_local_engine,
)
from copilot_api.transcription.media import MediaTools
from copilot_api.transcription.minutes import MockMinutesExtractor
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.pipeline import JobSpec, PipelineConfig, TranscriptionPipeline
from copilot_api.transcription.provider import CancellationToken, TranscriptionError
from copilot_api.transcription.settings import TranscriptionSettings
from copilot_api.transcription.whisper import FasterWhisperProvider, WhisperConfig


def build_provider(name: str, settings: TranscriptionSettings):
    if name == "mock":
        return MockTranscriptionProvider()
    if name == "faster_whisper":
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
    raise SystemExit(f"Unsupported provider for the CLI: {name}")


def cmd_hardware(settings: TranscriptionSettings) -> int:
    profile = detect_hardware()
    plans = {
        model: asdict(
            plan_local_engine(
                profile,
                model,
                device=settings.whisper_device,
                reserve_mb=settings.whisper_reserve_mb,
            )
        )
        for model in MODEL_REQUIREMENTS
    }
    print(json.dumps({"hardware": asdict(profile), "plans": plans}, ensure_ascii=False, indent=2))
    return 0


async def cmd_transcribe(args: argparse.Namespace, settings: TranscriptionSettings) -> int:
    source = Path(args.file)
    with source.open("rb") as handle:
        head = handle.read(64)
    try:
        validate_upload(source.name, head, source.stat().st_size, settings.limits())
    except AudioValidationError as error:
        print(json.dumps({"error": error.code}), file=sys.stderr)
        return 2
    pipeline = TranscriptionPipeline(
        build_provider(args.provider, settings),
        MediaTools(
            settings.ffmpeg_path,
            settings.ffprobe_path,
            timeout_seconds=settings.media_timeout_seconds,
        ),
        work_root=settings.work_dir,
        diarizer=MockDiarizer() if settings.diarization == "mock" else None,
        extractor=None if args.no_minutes else MockMinutesExtractor(),
        config=PipelineConfig(
            limits=settings.limits(),
            chunk_ms=settings.chunk_minutes * 60_000,
            overlap_ms=settings.chunk_overlap_seconds * 1000,
        ),
    )
    cancel = CancellationToken()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, cancel.cancel, "shutdown")
        except (NotImplementedError, RuntimeError):  # Windows
            pass

    def progress(stage, percent) -> None:
        print(f"{stage.value} {percent}%", file=sys.stderr)

    try:
        result = await pipeline.run(
            JobSpec(
                job_id="cli",
                audio_path=source,
                language=args.language,
                diarize=not args.no_diarize,
                meeting_date=date.fromisoformat(args.meeting_date) if args.meeting_date else None,
            ),
            cancel=cancel,
            progress=progress,
        )
    except TranscriptionError as error:
        print(json.dumps({"error": error.code, "message": str(error)}), file=sys.stderr)
        return 1
    output = {
        "duration_ms": result.transcript.duration_ms,
        "chunks": result.chunks,
        "provider": result.transcript.provider,
        "model": result.transcript.model,
        "warnings": list(result.warnings),
        "timings_ms": result.timings_ms,
        "segments": [asdict(segment) for segment in result.transcript.segments],
        "minutes": result.minutes.model_dump(mode="json") if result.minutes else None,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


def _queue_runtime(settings: TranscriptionSettings):  # noqa: ANN202
    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.database.engine import (
        create_database_engine,
        create_session_factory,
    )
    from copilot_api.transcription.storage import AudioStorage

    core = Settings()
    settings.ensure_allowed_for_environment(core.environment)
    engine = create_database_engine(core, application_name="copilot-transcription")
    storage = AudioStorage(settings.storage_dir, settings.storage_min_free_percent)
    storage.ensure_layout()
    return engine, create_session_factory(engine), storage


async def cmd_worker(settings: TranscriptionSettings) -> int:
    import logging
    import shutil

    from copilot_api.core.config import Settings
    from copilot_api.transcription.queue import PostgresJobSource, QueueConfig, run_maintenance
    from copilot_api.transcription.runtime import (
        ServiceConfig,
        SubprocessPipeline,
        build_pipeline,
        maintenance_ages,
        run_service,
        worker_id,
    )
    from copilot_api.transcription.worker import TranscriptionWorker, WorkerConfig

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if Settings().deployment_profile != "legacy" and settings.isolation != "subprocess":
        raise SystemExit("Managed workers require per-job isolation")
    if not settings.enabled:
        print("COPILOT_TRANSCRIPTION_PROVIDER is disabled; nothing to do.", file=sys.stderr)
        return 78
    for binary in (settings.ffmpeg_path, settings.ffprobe_path):
        if shutil.which(binary) is None:
            print(f"{binary} is not installed.", file=sys.stderr)
            return 78
    engine, factory, storage = _queue_runtime(settings)
    work_root = settings.work_dir
    work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks
    from copilot_api.transcription.indexing import NOOP_HOOKS

    source = PostgresJobSource(
        factory,
        storage,
        QueueConfig(
            worker_id=worker_id(),
            policy_settings=Settings(),
            provider=settings.provider,
            lease_seconds=settings.lease_seconds,
            retry_base_seconds=settings.retry_base_seconds,
            retry_max_seconds=settings.retry_max_seconds,
            failed_audio_retention_hours=settings.failed_audio_retention_hours,
            playback_retention_hours=settings.playback_retention_hours,
        ),
        hooks=SemanticIndexHooks() if Settings().semantic_enabled else NOOP_HOOKS,
    )
    pipeline = (
        SubprocessPipeline(settings, work_root)
        if settings.isolation == "subprocess"
        else build_pipeline(settings, work_root, session_factory=factory, core_settings=Settings())
    )
    timeout = settings.job_timeout_minutes * 60
    worker = TranscriptionWorker(
        source,
        pipeline,  # type: ignore[arg-type]  # same run() contract
        WorkerConfig(
            job_timeout_seconds=timeout,
            cancel_poll_seconds=settings.heartbeat_seconds,
            idle_sleep_seconds=settings.poll_seconds,
            max_attempts=settings.max_attempts,
        ),
    )
    abandon, orphan = maintenance_ages(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except (NotImplementedError, RuntimeError):  # Windows: no loop signal handlers
            signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))
    try:
        await run_service(
            worker,
            stop,
            maintenance=lambda: run_maintenance(
                factory, storage, upload_abandon=abandon, orphan_age=orphan
            ),
            config=ServiceConfig(heartbeat_file=work_root / "worker-heartbeat"),
            idle_seconds=settings.poll_seconds,
            work_root=work_root,
            job_timeout_seconds=timeout,
        )
    finally:
        close_pipeline = getattr(pipeline, "aclose", None)
        if close_pipeline is not None:
            await close_pipeline()
        await engine.dispose()
    return 0


async def cmd_maintenance(settings: TranscriptionSettings) -> int:
    from dataclasses import asdict as as_plain

    from copilot_api.transcription.queue import run_maintenance
    from copilot_api.transcription.runtime import maintenance_ages

    engine, factory, storage = _queue_runtime(settings)
    abandon, orphan = maintenance_ages(settings)
    try:
        report = await run_maintenance(factory, storage, upload_abandon=abandon, orphan_age=orphan)
    finally:
        await engine.dispose()
    print(json.dumps(as_plain(report)))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m copilot_api.transcription")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("hardware", help="detect CPU/RAM/GPU and plan local models")
    run = sub.add_parser("transcribe", help="run the pipeline on one local test file")
    run.add_argument("file")
    run.add_argument("--provider", choices=["mock", "faster_whisper"], default="mock")
    run.add_argument("--language", default="ru")
    run.add_argument("--meeting-date")
    run.add_argument("--no-diarize", action="store_true")
    run.add_argument("--no-minutes", action="store_true")
    sub.add_parser("worker", help="consume the PostgreSQL transcription queue (RC8.2)")
    sub.add_parser("maintenance", help="one retention / cleanup pass")
    args = parser.parse_args(argv)
    settings = TranscriptionSettings()
    if args.command == "hardware":
        return cmd_hardware(settings)
    if args.command == "worker":
        return asyncio.run(cmd_worker(settings))
    if args.command == "maintenance":
        return asyncio.run(cmd_maintenance(settings))
    return asyncio.run(cmd_transcribe(args, settings))


if __name__ == "__main__":
    raise SystemExit(main())
