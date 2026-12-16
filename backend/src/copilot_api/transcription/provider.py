"""TranscriptionProvider boundary: speech-to-text with timestamps and cooperative cancellation.

Implementations: mock (tests, demo), local faster-whisper (`whisper.py`, optional dependency, only
inside the transcription worker), later cloud SaluteSpeech / SpeechKit and a remote compute node.
The FastAPI process never calls a provider: it only stores the upload and queues a job.
"""

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from copilot_api.transcription.audio import AudioFormat


class TranscriptionError(Exception):
    """Base class. Messages must never contain audio content, transcript text or credentials."""

    code = "unknown"


class TranscriptionUnavailableError(TranscriptionError):
    """Temporary: engine not installed/loaded, out of memory, quota, network. Retried later."""

    code = "engine_unavailable"


class InsufficientStorageError(TranscriptionUnavailableError):
    """Not enough free disk in the worker's work directory right now; retried later."""

    code = "insufficient_storage"


class TranscriptionRejectedError(TranscriptionError):
    """Permanent: unsupported or corrupted audio, unsupported language. No retry."""

    code = "unsupported_format"


class TranscriptionTooLongError(TranscriptionRejectedError):
    code = "too_long"


class NoAudioError(TranscriptionRejectedError):
    code = "no_audio"


class TranscriptionCancelledError(TranscriptionError):
    """The owner cancelled the job or the worker is shutting down / hit its timeout."""

    code = "cancelled"


class CancellationToken:
    """Thread-safe flag checked between units of work (segments, chunks, ffmpeg polling).

    Works from asyncio code and from the thread that runs a blocking engine such as
    faster-whisper; a cancelled job stops at the next check and cleans up its temp files.
    """

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str | None = None

    def cancel(self, reason: str = "cancelled") -> None:
        self.reason = reason
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise TranscriptionCancelledError(self.reason or "cancelled")


# Progress callback: fraction of the current step in [0, 1]. Must be cheap and non-blocking.
ProgressCallback = Callable[[float], None]


@dataclass(frozen=True)
class TranscriptSegment:
    start_ms: int
    end_ms: int
    text: str
    speaker: str | None = None  # anonymous label within one recording: "S1", "S2", …
    confidence: float | None = None

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms < self.start_ms:
            raise ValueError("Segment timestamps must satisfy 0 <= start <= end.")
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError("Confidence must be within [0, 1].")


@dataclass(frozen=True)
class Transcript:
    language: str
    duration_ms: int
    segments: tuple[TranscriptSegment, ...]
    provider: str
    model: str
    diarized: bool = False
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        previous = 0
        for segment in self.segments:
            if segment.start_ms < previous:
                raise ValueError("Segments must be ordered by start time.")
            if segment.end_ms > self.duration_ms:
                raise ValueError("Segment ends after the recording.")
            previous = segment.start_ms

    @property
    def speakers(self) -> list[str]:
        seen: dict[str, None] = {}
        for segment in self.segments:
            if segment.speaker:
                seen.setdefault(segment.speaker, None)
        return list(seen)

    @property
    def text(self) -> str:
        return " ".join(segment.text for segment in self.segments)


@dataclass(frozen=True)
class ProviderCapabilities:
    formats: frozenset[AudioFormat]
    languages: frozenset[str]
    max_duration_seconds: int
    max_bytes: int
    diarization: bool
    runs_locally: bool  # audio stays inside our infrastructure
    sends_audio_to: str | None = None  # third party that receives audio, for the consent text
    notes: Sequence[str] = field(default_factory=tuple)


@dataclass(frozen=True)
class TranscriptionRequest:
    audio_path: Path  # normalized audio prepared by the worker (16 kHz mono)
    audio_format: AudioFormat
    language: str = "ru"
    diarize: bool = True
    expected_speakers: int | None = None
    vocabulary: tuple[str, ...] = ()  # names/terms hints where the engine supports them
    duration_ms: int | None = None  # from ffprobe; providers use it to clamp timestamps


class TranscriptionProvider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    async def transcribe(
        self,
        request: TranscriptionRequest,
        *,
        cancel: CancellationToken | None = None,
        progress: ProgressCallback | None = None,
    ) -> Transcript:
        """Must check `cancel` regularly and raise TranscriptionCancelledError when it is set."""
        ...
