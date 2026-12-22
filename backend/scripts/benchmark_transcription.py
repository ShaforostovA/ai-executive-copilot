"""Local faster-whisper benchmark (RC8): CPU and CUDA, synthetic or explicitly permitted audio.

Never downloads model weights. Put CTranslate2 weights on disk yourself first, for example
(an explicit, one-time operator action, outside this script):

    huggingface-cli download Systran/faster-whisper-small --local-dir /models/faster-whisper-small

Examples (from backend/, with requirements-transcription.txt installed in the venv):

    python scripts/benchmark_transcription.py --model small \\
        --model-path small=/models/faster-whisper-small --device cpu --repeats 3 \\
        --synthetic-repeats 3 --output bench-cpu.json

    python scripts/benchmark_transcription.py --model small --model large-v3-turbo \\
        --model-dir /models/hf-cache --device cuda --output bench-cuda.json

    python scripts/benchmark_transcription.py --model small --model-dir /models/hf-cache \\
        --audio test-tone-speech.wav --reference test.txt --audio-permitted

See docs/architecture/MEETING_TRANSCRIPTION_BENCHMARK.md.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

from copilot_api.transcription.benchmark import (
    BenchmarkOptions,
    make_synthetic_audio,
    operator_audio,
    run_benchmark,
)
from copilot_api.transcription.evaluation import action_metrics, name_metrics
from copilot_api.transcription.hardware import MODEL_REQUIREMENTS


def _model_paths(values: list[str]) -> dict[str, Path]:
    paths: dict[str, Path] = {}
    for value in values:
        name, _, path = value.partition("=")
        if name not in MODEL_REQUIREMENTS or not path:
            raise SystemExit(f"--model-path expects <model>=<dir>, got {value!r}")
        paths[name] = Path(path)
    return paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", action="append", choices=sorted(MODEL_REQUIREMENTS))
    parser.add_argument("--device", action="append", choices=["cpu", "cuda", "auto"])
    parser.add_argument("--model-dir", type=Path, help="Hugging Face cache with the weights")
    parser.add_argument(
        "--model-path", action="append", default=[], help="<model>=<CTranslate2 dir>"
    )
    parser.add_argument("--repeats", type=int, default=2, help="timed runs per model/device")
    parser.add_argument("--beam-size", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--vad", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--chunk-minutes", type=int, choices=range(1, 61), default=10)
    parser.add_argument("--overlap-seconds", type=int, choices=range(31), default=2)
    parser.add_argument("--language", default="ru")
    parser.add_argument("--allow-slow-cpu", action="store_true")
    parser.add_argument("--reserve-mb", type=int, default=1024)
    parser.add_argument(
        "--synthetic-repeats", type=int, default=3, help="script repeats (~40 s each)"
    )
    parser.add_argument("--audio", type=Path, help="explicitly permitted test audio instead")
    parser.add_argument("--reference", type=Path, help="reference text for --audio")
    parser.add_argument("--control", type=Path, help="JSON reference with names and expected tasks")
    parser.add_argument(
        "--review", type=Path, help="Local JSON of reviewed, unedited task predictions"
    )
    parser.add_argument("--audio-permitted", action="store_true")
    parser.add_argument("--keep-text", action="store_true", help="include hypotheses in JSON")
    parser.add_argument("--output", type=Path, help="write the JSON report here")
    args = parser.parse_args(argv)
    if args.reference and not args.audio:
        parser.error("--reference requires --audio")
    if args.control and not args.reference or args.review and not args.control:
        parser.error("--review requires --control, which requires --audio and --reference")
    if args.audio and args.keep_text:
        parser.error("Operator audio reports must not contain the transcript.")
    if args.repeats < 1 or args.overlap_seconds * 2 >= args.chunk_minutes * 60:
        parser.error("Use positive repeats and overlap shorter than half a chunk.")

    with tempfile.TemporaryDirectory(prefix="copilot-bench-") as scratch:
        if args.audio is not None:
            audio = operator_audio(args.audio, args.reference, permitted=args.audio_permitted)
        else:
            audio = make_synthetic_audio(Path(scratch) / "synthetic.wav", args.synthetic_repeats)
        names = ()
        actions = None
        if args.control:
            try:
                control = json.loads(args.control.read_text(encoding="utf-8-sig"))
                names = tuple(control["names"])
                name_metrics(audio.reference, "", names)
                if args.review:
                    review = json.loads(args.review.read_text(encoding="utf-8-sig"))
                    if review["audio_sha256"] != audio.sha256:
                        parser.error("Review and audio checksums differ.")
                    actions = action_metrics(control["expected"], review["action_items"])
            except (TypeError, KeyError, ValueError, AttributeError):
                parser.error("Invalid reference or review. Check names, task IDs and dates.")
        report = run_benchmark(
            audio,
            BenchmarkOptions(
                models=tuple(args.model or ["small"]),
                devices=tuple(args.device or ["cpu"]),
                model_dir=args.model_dir,
                model_paths=_model_paths(args.model_path),
                repeats=args.repeats,
                beam_size=args.beam_size,
                vad_filter=args.vad,
                chunk_minutes=args.chunk_minutes,
                overlap_seconds=args.overlap_seconds,
                names=names,
                language=args.language,
                allow_slow_cpu=args.allow_slow_cpu,
                reserve_mb=args.reserve_mb,
                work_dir=Path(scratch) / "work",
                keep_text=args.keep_text,
            ),
        )
    report["reviewed_actions"] = actions
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if all(case["status"] == "ok" for case in report["cases"]) else 1


if __name__ == "__main__":
    sys.exit(main())
