"""Contract tests every TranscriptionProvider implementation must pass.

The local faster-whisper adapter is exercised through a fake `faster_whisper` module with the
same API surface (WhisperModel.transcribe → lazy segment generator, info), so the contract runs
in CI without the optional dependency, model weights or a GPU.
"""

import asyncio
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from rc8_audio_fixtures import write_wav

from copilot_api.transcription.audio import AudioFormat
from copilot_api.transcription.hardware import HardwareProfile
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.provider import (
    CancellationToken,
    Transcript,
    TranscriptionCancelledError,
    TranscriptionProvider,
    TranscriptionRejectedError,
    TranscriptionRequest,
    TranscriptionUnavailableError,
)
from copilot_api.transcription.whisper import FasterWhisperProvider, WhisperConfig

BIG_HOST = HardwareProfile(
    cpu_count=8,
    memory_total_mb=16_000,
    memory_available_mb=12_000,
    cuda_devices=0,
    cuda_source="not_installed",
)


@dataclass
class FakeSegment:
    start: float
    end: float
    text: str
    avg_logprob: float = -0.2


class FakeWhisperModel:
    instances: list["FakeWhisperModel"] = []

    def __init__(self, model, **kwargs) -> None:
        self.model = model
        self.kwargs = kwargs
        self.decoded = 0
        self.on_segment = None
        FakeWhisperModel.instances.append(self)

    def transcribe(self, path, **kwargs):
        assert Path(path).exists()
        self.transcribe_kwargs = kwargs
        lines = [
            (0.0, 4.2, " Коллеги, начинаем. "),
            (4.5, 9.0, "Решение: запуск переносим на 15 декабря."),
            (9.0, 9.0, "   "),  # empty text is dropped
            (9.4, 14.8, "Поручение: Мария, подготовь медиаплан до 12.12."),
            (15.0, 21.0, "Вопрос: нужен ли пресс-релиз?"),
        ]

        def generate():
            for start, end, text in lines:
                self.decoded += 1
                if self.on_segment is not None:
                    self.on_segment(self.decoded)
                yield FakeSegment(start, end, text)

        return generate(), SimpleNamespace(duration=21.5, language="ru")


def fake_loader(name: str):
    if name == "faster_whisper":
        return SimpleNamespace(WhisperModel=FakeWhisperModel)
    raise ImportError(name)


def missing_loader(name: str):
    raise ImportError(name)


def whisper_provider(tmp_path: Path, **overrides) -> FasterWhisperProvider:
    config = WhisperConfig(model="small", model_dir=tmp_path / "models", **overrides)
    return FasterWhisperProvider(config, hardware=BIG_HOST, module_loader=fake_loader)


def mock_provider(tmp_path: Path) -> MockTranscriptionProvider:
    return MockTranscriptionProvider()


PROVIDERS = {"mock": mock_provider, "faster_whisper": whisper_provider}


@pytest.fixture(params=sorted(PROVIDERS))
def provider(request, tmp_path) -> TranscriptionProvider:
    return PROVIDERS[request.param](tmp_path)


@pytest.fixture
def audio(tmp_path) -> Path:
    return write_wav(tmp_path / "synthetic.wav", 2.0)


def request_for(path: Path, **overrides) -> TranscriptionRequest:
    values = {"audio_path": path, "audio_format": AudioFormat.WAV, "language": "ru"}
    values.update(overrides)
    return TranscriptionRequest(**values)


def run(coro):
    return asyncio.run(coro)


def test_contract_returns_ordered_segments_within_duration(provider, audio) -> None:
    progress: list[float] = []
    transcript = run(provider.transcribe(request_for(audio), progress=progress.append))
    assert isinstance(transcript, Transcript)
    assert transcript.segments, "a provider must return text for speech"
    starts = [segment.start_ms for segment in transcript.segments]
    assert starts == sorted(starts)
    assert all(0 <= s.start_ms <= s.end_ms <= transcript.duration_ms for s in transcript.segments)
    assert all(s.text.strip() == s.text and s.text for s in transcript.segments)
    assert all(s.confidence is None or 0 <= s.confidence <= 1 for s in transcript.segments)
    assert transcript.language == "ru" and transcript.provider == provider.name
    assert progress == sorted(progress) and all(0 <= p <= 1 for p in progress)


def test_contract_pre_cancelled_job_does_no_work(provider, audio) -> None:
    cancel = CancellationToken()
    cancel.cancel("cancelled")
    with pytest.raises(TranscriptionCancelledError):
        run(provider.transcribe(request_for(audio), cancel=cancel))


def test_contract_rejects_unsupported_language(provider, audio) -> None:
    with pytest.raises(TranscriptionRejectedError):
        run(provider.transcribe(request_for(audio, language="xx")))


def test_contract_capabilities_are_declared(provider) -> None:
    caps = provider.capabilities
    assert "ru" in caps.languages and caps.formats and caps.max_duration_seconds > 0
    assert caps.runs_locally is True and caps.sends_audio_to is None


def test_contract_errors_carry_codes_without_content(provider, audio) -> None:
    for error in (
        TranscriptionCancelledError("x"),
        TranscriptionRejectedError("x"),
        TranscriptionUnavailableError("x"),
    ):
        assert error.code in {"cancelled", "unsupported_format", "engine_unavailable"}


# --- faster-whisper adapter specifics -----------------------------------------------------------


def test_whisper_is_lazy_and_maps_segments(tmp_path, audio) -> None:
    FakeWhisperModel.instances.clear()
    provider = whisper_provider(tmp_path)
    assert not provider.loaded and FakeWhisperModel.instances == []  # nothing loaded at init
    transcript = run(provider.transcribe(request_for(audio, vocabulary=("Мария", "медиаплан"))))
    assert provider.loaded and len(FakeWhisperModel.instances) == 1
    model = FakeWhisperModel.instances[0]
    assert model.kwargs["local_files_only"] is True  # never downloads implicitly
    assert model.kwargs["device"] == "cpu" and model.kwargs["compute_type"] == "int8"
    assert model.kwargs["num_workers"] == 1
    assert "Мария" in model.transcribe_kwargs["initial_prompt"]
    assert [s.text for s in transcript.segments][0] == "Коллеги, начинаем."
    assert len(transcript.segments) == 4 and transcript.duration_ms == 21_500
    assert transcript.segments[0].confidence == pytest.approx(math.exp(-0.2), abs=1e-3)
    run(provider.transcribe(request_for(audio)))
    assert len(FakeWhisperModel.instances) == 1  # model is reused within the worker


def test_whisper_cancel_mid_decoding_stops_iteration(tmp_path, audio) -> None:
    FakeWhisperModel.instances.clear()
    provider = whisper_provider(tmp_path)
    cancel = CancellationToken()
    run(provider.transcribe(request_for(audio)))  # load
    model = FakeWhisperModel.instances[0]
    model.decoded = 0
    model.on_segment = lambda count: cancel.cancel("cancelled") if count == 2 else None
    with pytest.raises(TranscriptionCancelledError):
        run(provider.transcribe(request_for(audio), cancel=cancel))
    assert model.decoded == 2  # stopped right after the cancel, did not decode the rest


def test_whisper_unavailable_cases(tmp_path, audio) -> None:
    missing = FasterWhisperProvider(
        WhisperConfig(model_dir=tmp_path), hardware=BIG_HOST, module_loader=missing_loader
    )
    with pytest.raises(TranscriptionUnavailableError, match="not installed"):
        run(missing.transcribe(request_for(audio)))
    no_dir = FasterWhisperProvider(WhisperConfig(), hardware=BIG_HOST, module_loader=fake_loader)
    with pytest.raises(TranscriptionUnavailableError, match="downloads are disabled"):
        run(no_dir.transcribe(request_for(audio)))
    vps = HardwareProfile(2, 3_800, 1_900, 0, "not_installed")
    refused = FasterWhisperProvider(
        WhisperConfig(model="small", model_dir=tmp_path), hardware=vps, module_loader=fake_loader
    )
    with pytest.raises(TranscriptionUnavailableError, match="refused"):
        run(refused.transcribe(request_for(audio)))
    with pytest.raises(TranscriptionRejectedError):
        run(whisper_provider(tmp_path).transcribe(request_for(audio, audio_format=AudioFormat.MP3)))


def test_whisper_model_load_failure_is_unavailable(tmp_path, audio) -> None:
    class Broken:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("weights missing")

    provider = FasterWhisperProvider(
        WhisperConfig(model_dir=tmp_path),
        hardware=BIG_HOST,
        module_loader=lambda name: SimpleNamespace(WhisperModel=Broken),
    )
    with pytest.raises(TranscriptionUnavailableError, match="RuntimeError"):
        run(provider.transcribe(request_for(audio)))


def test_whisper_loads_once_under_concurrency(tmp_path, audio) -> None:
    FakeWhisperModel.instances.clear()
    provider = whisper_provider(tmp_path)
    threads = [threading.Thread(target=provider._load) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(FakeWhisperModel.instances) == 1


def test_application_import_does_not_load_speech_engines() -> None:
    import subprocess
    import sys

    code = (
        "import sys, copilot_api.main, copilot_api.transcription.whisper, "
        "copilot_api.transcription.__main__;"
        "print(any(m in sys.modules for m in ('faster_whisper','ctranslate2','torch')))"
    )
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert output == "False"
