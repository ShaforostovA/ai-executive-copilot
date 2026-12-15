"""Local faster-whisper adapter (optional dependency, transcription worker only).

* `faster_whisper` is imported lazily on the first transcription, never at application start;
  the API image does not need it (see backend/requirements-transcription.txt).
* Model weights are never downloaded implicitly: by default `local_files_only=True` and the
  model must already be in `model_dir` (baked into a worker image or a mounted volume).
* Before loading, the hardware plan must allow the model (no OOM on the 2 vCPU VPS).
* Decoding runs in a thread; cancellation is checked between segments (faster-whisper yields
  segments lazily, so a cancelled job stops within one segment).
* Errors are classified: out-of-memory (RAM or CUDA) is temporary and retried, anything else
  is a permanent rejection of that audio. Only the exception type reaches the message.
* Known Whisper hallucinations are filtered: silence decoded as text (high no-speech
  probability with low confidence), the Russian subtitle-credit phrases the model learned from
  film subtitles, and repetition loops. The count goes into `asr_hallucinations_filtered`.
"""

import asyncio
import importlib
import math
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from copilot_api.transcription.audio import AudioFormat
from copilot_api.transcription.hardware import (
    EnginePlan,
    HardwareProfile,
    detect_hardware,
    plan_local_engine,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    ProgressCallback,
    ProviderCapabilities,
    Transcript,
    TranscriptionRejectedError,
    TranscriptionRequest,
    TranscriptionUnavailableError,
    TranscriptSegment,
)


@dataclass(frozen=True)
class WhisperConfig:
    model: str = "small"
    model_dir: Path | None = None  # Hugging Face cache layout (models--Systran--faster-whisper-…)
    # Or a plain CTranslate2 model directory (model.bin, config.json, tokenizer.json, …); then
    # `model` only selects the hardware requirement used for planning.
    model_path: Path | None = None
    device: str = "auto"  # auto | cpu | cuda
    allow_download: bool = False  # explicit opt-in, never in production
    allow_slow_cpu: bool = False  # run a model below its recommended CPU count (dev only)
    beam_size: int = 1  # greedy: ~2× faster on CPU, small quality cost
    vad_filter: bool = True  # skip silence; fewer hallucinated phrases on pauses
    reserve_mb: int = 1024


class FasterWhisperProvider:
    name = "faster_whisper"

    def __init__(
        self,
        config: WhisperConfig,
        *,
        hardware: HardwareProfile | None = None,
        module_loader=importlib.import_module,
    ) -> None:
        self.config = config
        self._hardware = hardware
        self._module_loader = module_loader
        self._model: Any = None
        self._plan: EnginePlan | None = None
        self._lock = threading.Lock()
        self.capabilities = ProviderCapabilities(
            # The worker always hands over normalized 16 kHz mono FLAC (see media.py).
            formats=frozenset({AudioFormat.FLAC, AudioFormat.WAV}),
            languages=frozenset({"ru", "en"}),
            max_duration_seconds=4 * 60 * 60,
            max_bytes=1024 * 1024 * 1024,
            diarization=False,
            runs_locally=True,
            sends_audio_to=None,
            notes=("Speaker separation comes from a separate diarizer.",),
        )

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def plan(self) -> EnginePlan:
        if self._plan is None:
            profile = self._hardware or detect_hardware()
            self._plan = plan_local_engine(
                profile,
                self.config.model,
                device=self.config.device,
                reserve_mb=self.config.reserve_mb,
                allow_slow_cpu=self.config.allow_slow_cpu,
            )
        return self._plan

    def _load(self) -> Any:
        with self._lock:
            if self._model is not None:
                return self._model
            plan = self.plan()
            if not plan.allowed:
                raise TranscriptionUnavailableError(f"Local model refused: {plan.reason}.")
            try:
                module = self._module_loader("faster_whisper")
            except ImportError as error:
                raise TranscriptionUnavailableError(
                    "faster-whisper is not installed in this worker."
                ) from error
            model_path = self.config.model_path
            if model_path is not None and not (model_path / "model.bin").is_file():
                raise TranscriptionUnavailableError(
                    "The configured model directory has no CTranslate2 weights (model.bin)."
                )
            if (
                model_path is None
                and self.config.model_dir is None
                and not (self.config.allow_download)
            ):
                raise TranscriptionUnavailableError(
                    "No local model directory configured and downloads are disabled."
                )
            try:
                self._model = module.WhisperModel(
                    str(model_path) if model_path is not None else self.config.model,
                    device=plan.device,
                    compute_type=plan.compute_type,
                    cpu_threads=plan.cpu_threads,
                    num_workers=1,
                    download_root=str(self.config.model_dir) if self.config.model_dir else None,
                    local_files_only=not self.config.allow_download,
                )
            except MemoryError as error:
                raise TranscriptionUnavailableError(
                    "Not enough memory to load the model."
                ) from error
            except Exception as error:  # noqa: BLE001 - missing weights, CUDA errors, …
                raise TranscriptionUnavailableError(
                    f"Local model could not be loaded ({type(error).__name__})."
                ) from error
            return self._model

    async def transcribe(
        self,
        request: TranscriptionRequest,
        *,
        cancel: CancellationToken | None = None,
        progress: ProgressCallback | None = None,
    ) -> Transcript:
        if request.language not in self.capabilities.languages:
            raise TranscriptionRejectedError("Language is not supported by the local model.")
        if request.audio_format not in self.capabilities.formats:
            raise TranscriptionRejectedError("The local model expects normalized FLAC/WAV.")
        if cancel is not None:
            cancel.raise_if_cancelled()
        return await asyncio.to_thread(self._transcribe_sync, request, cancel, progress)

    def _transcribe_sync(
        self,
        request: TranscriptionRequest,
        cancel: CancellationToken | None,
        progress: ProgressCallback | None,
    ) -> Transcript:
        model = self._load()
        prompt = (
            "Участники и термины: " + ", ".join(request.vocabulary[:50])
            if request.vocabulary
            else None
        )
        try:
            raw_segments, info = model.transcribe(
                str(request.audio_path),
                language=request.language,
                beam_size=self.config.beam_size,
                vad_filter=self.config.vad_filter,
                word_timestamps=False,
                condition_on_previous_text=False,  # limits repetition loops on long audio
                initial_prompt=prompt,
            )
        except Exception as error:  # noqa: BLE001
            raise _classify_engine_error(error) from error
        duration_ms = request.duration_ms or int(round(float(info.duration) * 1000))
        segments: list[TranscriptSegment] = []
        previous_start = 0
        filtered = 0
        recent: list[str] = []
        iterator = iter(raw_segments)
        while True:
            if cancel is not None:
                cancel.raise_if_cancelled()
            try:  # lazy: decoding happens while iterating, so errors surface here too
                raw = next(iterator)
            except StopIteration:
                break
            except Exception as error:  # noqa: BLE001
                raise _classify_engine_error(error) from error
            text = str(raw.text).strip()
            if not text:
                continue
            if is_hallucination(raw, text, recent):
                filtered += 1
                continue
            recent = [*recent[-(_REPEAT_LIMIT - 1) :], _normalized(text)]
            start = max(previous_start, min(int(round(raw.start * 1000)), duration_ms))
            end = max(start, min(int(round(raw.end * 1000)), duration_ms))
            confidence = None
            avg_logprob = getattr(raw, "avg_logprob", None)
            if avg_logprob is not None:
                confidence = round(min(1.0, max(0.0, math.exp(float(avg_logprob)))), 3)
            segments.append(TranscriptSegment(start, end, text, None, confidence))
            previous_start = start
            if progress is not None and duration_ms:
                progress(min(1.0, end / duration_ms))
        return Transcript(
            language=getattr(info, "language", None) or request.language,
            duration_ms=duration_ms,
            segments=tuple(segments),
            provider=self.name,
            model=f"faster-whisper:{self.config.model}",
            diarized=False,
            warnings=("asr_hallucinations_filtered",) if filtered else (),
        )


def _classify_engine_error(error: BaseException) -> Exception:
    """Out of memory (host or CUDA) is temporary; any other engine error rejects the audio."""
    name = type(error).__name__
    lowered = str(error).lower()
    if isinstance(error, MemoryError) or "out of memory" in lowered or "cuda" in lowered:
        return TranscriptionUnavailableError(
            f"The engine ran out of memory or its device failed ({name})."
        )
    return TranscriptionRejectedError(f"The audio could not be transcribed ({name}).")


# Phrases Whisper emits on silence/music in Russian (learned from subtitle credits).
_HALLUCINATIONS = re.compile(
    r"^(?:субтитры|редактор субтитров|корректор|продолжение следует|спасибо за просмотр|"
    r"подписывайтесь на канал|ставьте лайки|dimatorzok|субтитры сделал|субтитры создавал)"
    r"[\w\s.,:!\-]*$",
    re.IGNORECASE,
)
_NO_SPEECH_PROB = 0.6
_LOW_LOGPROB = -1.0
_REPEAT_LIMIT = 3  # the same text three times in a row is a decoding loop


def _normalized(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def is_hallucination(raw: Any, text: str, recent: list[str]) -> bool:
    no_speech = getattr(raw, "no_speech_prob", None)
    logprob = getattr(raw, "avg_logprob", None)
    if (
        no_speech is not None
        and logprob is not None
        and float(no_speech) > _NO_SPEECH_PROB
        and float(logprob) < _LOW_LOGPROB
    ):
        return True
    if _HALLUCINATIONS.match(text.strip()):
        return True
    normalized = _normalized(text)
    return (
        len(recent) >= _REPEAT_LIMIT - 1
        and bool(normalized)
        and all(item == normalized for item in recent[-(_REPEAT_LIMIT - 1) :])
    )
