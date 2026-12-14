"""Transcription worker CLI (never imported by the FastAPI application).

    python -m copilot_api.transcription hardware
    python -m copilot_api.transcription transcribe FILE [--provider mock|faster_whisper]
        [--language ru] [--meeting-date 2026-12-10] [--no-diarize] [--no-minutes]

`transcribe` runs one synthetic or permitted test file through the full pipeline locally and
prints JSON (transcript + minutes). It is the smoke test for a worker image or an external
compute node; the queue-driven `worker` command arrives with the database queue in RC8.2.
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
    args = parser.parse_args(argv)
    settings = TranscriptionSettings()
    if args.command == "hardware":
        return cmd_hardware(settings)
    return asyncio.run(cmd_transcribe(args, settings))


if __name__ == "__main__":
    raise SystemExit(main())
