"""The faster-whisper benchmark harness, exercised with a fake engine (no weights, no network)."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rc8_audio_fixtures import write_wav

from copilot_api.transcription.benchmark import (
    SYNTHETIC_SCRIPT,
    BenchmarkOptions,
    make_synthetic_audio,
    operator_audio,
    run_benchmark,
    synthetic_reference,
)
from copilot_api.transcription.hardware import HardwareProfile

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
HAS_ESPEAK = shutil.which("espeak-ng") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")
CPU_HOST = HardwareProfile(4, 8_000, 6_000, 0, "not_installed")
SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"


class EchoModel:
    """Returns the synthetic script as segments, so CER/WER must be exactly 0."""

    created: list[dict] = []

    def __init__(self, model, **kwargs) -> None:
        EchoModel.created.append({"model": model, **kwargs})

    def transcribe(self, path, **kwargs):
        duration = 5.0
        step = duration / len(SYNTHETIC_SCRIPT)
        segments = [
            SimpleNamespace(
                start=i * step, end=(i + 1) * step, text=t, avg_logprob=-0.1, no_speech_prob=0.0
            )
            for i, t in enumerate(SYNTHETIC_SCRIPT)
        ]
        return iter(segments), SimpleNamespace(duration=duration, language="ru")


def echo_loader(name):
    if name == "faster_whisper":
        return SimpleNamespace(WhisperModel=EchoModel, __version__="fake")
    raise ImportError(name)


def fake_espeak(command, **kwargs):
    write_wav(Path(command[command.index("-w") + 1]), 5.0, rate=22_050)


def test_synthetic_audio_uses_the_fixed_script(tmp_path) -> None:
    audio = make_synthetic_audio(tmp_path / "s.wav", 2, runner=fake_espeak)
    assert audio.source == "synthetic-espeak-ng"
    assert audio.reference == synthetic_reference(2)
    assert audio.reference.count(SYNTHETIC_SCRIPT[0]) == 2
    assert len(audio.sha256) == 64


@pytest.mark.skipif(not (HAS_ESPEAK and HAS_FFMPEG), reason="espeak-ng/ffmpeg not installed")
def test_real_espeak_produces_russian_speech(tmp_path) -> None:
    import asyncio

    from copilot_api.transcription.media import MediaTools

    audio = make_synthetic_audio(tmp_path / "s.wav", 1)
    duration = asyncio.run(MediaTools().probe(audio.path)).duration_seconds
    assert 20 < duration < 90  # ≈ 40 s of speech for one repeat


def test_operator_audio_requires_explicit_permission(tmp_path) -> None:
    wav = write_wav(tmp_path / "t.wav", 1.0)
    with pytest.raises(RuntimeError, match="permitted"):
        operator_audio(wav, None, permitted=False)
    reference = tmp_path / "ref.txt"
    reference.write_text("эталон", encoding="utf-8")
    audio = operator_audio(wav, reference, permitted=True)
    assert (audio.source, audio.reference) == ("operator-provided", "эталон")


@needs_ffmpeg
def test_benchmark_report_with_fake_engine(tmp_path) -> None:
    EchoModel.created.clear()
    audio = make_synthetic_audio(tmp_path / "s.wav", 1, runner=fake_espeak)
    report = run_benchmark(
        audio,
        BenchmarkOptions(
            models=("small", "large-v3"),
            devices=("cpu", "cuda"),
            model_dir=tmp_path / "hf-cache",
            repeats=2,
            work_dir=tmp_path / "work",
        ),
        hardware=CPU_HOST,
        module_loader=echo_loader,
    )
    cases = {(c["model"], c["device_requested"]): c for c in report["cases"]}
    ok = cases[("small", "cpu")]
    assert ok["status"] == "ok" and len(ok["runs"]) == 2
    assert ok["load_seconds"] >= 0 and ok["compute_type"] == "int8"
    run = ok["runs"][0]
    assert run["wer"] == 0.0 and run["cer"] == 0.0 and run["rtf"] > 0
    assert run["peak_rss_mb"] > 0 and run["text"] is None  # no transcript text by default
    assert set(run["timings_ms"]) >= {"probe", "normalize", "transcribe"}
    assert ok["summary"]["median_cer"] == 0.0
    assert cases[("small", "cuda")]["status"] == "refused"  # no GPU on this host
    assert cases[("large-v3", "cpu")]["status"] == "refused"  # planned out, not an OOM attempt
    assert report["options"]["downloads"] == "disabled"
    assert all(created["local_files_only"] is True for created in EchoModel.created)
    assert report["environment"]["faster_whisper"] == "fake"
    assert report["audio"]["has_reference"] is True
    json.dumps(report)  # serializable as is
    assert list((tmp_path / "work").iterdir()) == []


@needs_ffmpeg
def test_benchmark_without_engine_or_weights_is_reported_not_raised(tmp_path) -> None:
    audio = operator_audio(write_wav(tmp_path / "t.wav", 2.0), None, permitted=True)

    def missing(name):
        raise ImportError(name)

    report = run_benchmark(
        audio,
        BenchmarkOptions(models=("small",), devices=("cpu",), work_dir=tmp_path / "w"),
        hardware=CPU_HOST,
        module_loader=missing,
    )
    assert report["cases"][0]["status"] == "unavailable"
    assert "not installed" in report["cases"][0]["reason"]

    weights = tmp_path / "ct2-small"
    weights.mkdir()  # no model.bin: refused before WhisperModel is ever constructed
    report = run_benchmark(
        audio,
        BenchmarkOptions(
            models=("small",),
            devices=("cpu",),
            model_paths={"small": weights},
            work_dir=tmp_path / "w",
        ),
        hardware=CPU_HOST,
        module_loader=echo_loader,
    )
    assert "model.bin" in report["cases"][0]["reason"]
    (weights / "model.bin").write_bytes(b"\0")
    EchoModel.created.clear()
    report = run_benchmark(
        audio,
        BenchmarkOptions(
            models=("small",),
            devices=("cpu",),
            model_paths={"small": weights},
            work_dir=tmp_path / "w",
        ),
        hardware=CPU_HOST,
        module_loader=echo_loader,
    )
    assert report["cases"][0]["status"] == "ok"
    assert EchoModel.created[0]["model"] == str(weights)


@needs_ffmpeg
def test_cli_writes_json_and_fails_when_the_engine_is_missing(tmp_path, monkeypatch) -> None:
    if importlib.util.find_spec("faster_whisper") is not None:
        pytest.skip("faster-whisper is installed here; the CLI would try the real engine")
    spec = importlib.util.spec_from_file_location(
        "bench_cli", SCRIPT_DIR / "benchmark_transcription.py"
    )
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    wav = write_wav(tmp_path / "t.wav", 2.0)
    output = tmp_path / "report.json"
    monkeypatch.setattr(sys, "stdout", open(tmp_path / "stdout.txt", "w"))  # noqa: SIM115
    code = cli.main(
        ["--audio", str(wav), "--audio-permitted", "--model", "tiny", "--output", str(output)]
    )
    sys.stdout.close()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert code == 1 and report["cases"][0]["status"] == "unavailable"
    with pytest.raises(RuntimeError, match="permitted"):
        cli.main(["--audio", str(wav)])


@pytest.mark.skipif(
    importlib.util.find_spec("faster_whisper") is None, reason="faster-whisper not installed"
)
def test_real_faster_whisper_api_surface_and_offline_refusal(tmp_path) -> None:
    """With the optional dependency installed: our kwargs exist, and no weights → no download."""
    import inspect

    import av
    import faster_whisper
    from faster_whisper.transcribe import Segment

    init = inspect.signature(faster_whisper.WhisperModel.__init__).parameters
    transcribe = inspect.signature(faster_whisper.WhisperModel.transcribe).parameters
    for name in ("device", "compute_type", "cpu_threads", "num_workers", "download_root"):
        assert name in init
    assert "local_files_only" in init
    for name in ("language", "beam_size", "vad_filter", "condition_on_previous_text"):
        assert name in transcribe
    assert {"start", "end", "text", "avg_logprob", "no_speech_prob"} <= set(
        Segment.__dataclass_fields__
    )
    if HAS_FFMPEG:
        audio_path = write_wav(tmp_path / "t.wav", 1.0)
        with av.open(str(audio_path), mode="r", metadata_errors="ignore"):
            pass
        audio = operator_audio(audio_path, None, permitted=True)
        report = run_benchmark(
            audio,
            BenchmarkOptions(
                models=("tiny",),
                devices=("cpu",),
                model_dir=tmp_path / "empty-cache",
                work_dir=tmp_path / "w",
            ),
            hardware=CPU_HOST,
        )
        assert report["cases"][0]["status"] == "unavailable"
        assert not (tmp_path / "empty-cache").exists() or not any(
            (tmp_path / "empty-cache").rglob("*.bin")
        )


def test_review_metrics_keep_speech_and_task_errors_separate():
    from copilot_api.transcription.evaluation import action_metrics, name_metrics

    assert name_metrics("Анна, Анна и Игорь", "АННА и Игорь, Игорь", ["Анна", "Игорь"]) == {
        "expected": 3,
        "recognized": 2,
        "extra_known_mentions": 1,
    }
    with pytest.raises(ValueError):
        name_metrics("Анна", "", ["Анна", "анна"])
    expected = [
        {"id": "a", "assignee": "Анна", "due_date": None},
        {"id": "b", "assignee": None, "due_date": "2026-12-24"},
        {"id": "c", "assignee": "Игорь", "due_date": None},
    ]
    first = {
        "match": "a",
        "text": "План",
        "assignee": "анна",
        "due_date": None,
        "due_text": "завтра",
    }
    second = {"match": "b", "text": "Отчёт", "assignee": "Игорь", "due_date": "2026-12-24"}
    metrics = action_metrics(expected, [first, first, second, {**second, "match": None}])
    assert metrics == {
        "expected": 3,
        "predicted": 4,
        "matched": 2,
        "missed": 1,
        "invented": 1,
        "duplicates": 1,
        "recall": 2 / 3,
        "precision": 0.5,
        "correct_assignees": 1,
        "correct_deadlines": 1,
        "fully_correct": 0,
    }
    assert action_metrics([], [])["recall"] is None
    with pytest.raises(ValueError):
        action_metrics(expected, [{**first, "match": "unknown"}])


@needs_ffmpeg
def test_language_vad_and_beam_reach_engine(tmp_path, monkeypatch):
    seen = []
    transcribe = EchoModel.transcribe

    def track(self, path, **options):
        seen.append(options)
        return transcribe(self, path, **options)

    monkeypatch.setattr(EchoModel, "transcribe", track)
    report = run_benchmark(
        make_synthetic_audio(tmp_path / "s.wav", 1, runner=fake_espeak),
        BenchmarkOptions(
            models=("small",),
            devices=("cpu",),
            repeats=1,
            work_dir=tmp_path / "work",
            language="en",
            model_dir=tmp_path / "model",
            beam_size=5,
            vad_filter=False,
            names=("Мария",),
        ),
        hardware=CPU_HOST,
        module_loader=echo_loader,
    )
    assert seen[0]["language"] == "en" and seen[0]["beam_size"] == 5
    assert seen[0]["vad_filter"] is False
    assert report["cases"][0]["runs"][0]["names"]["recognized"] == 1
