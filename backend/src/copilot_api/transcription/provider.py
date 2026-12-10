"""TranscriptionProvider boundary: speech-to-text with optional speaker separation.

Implementations (planned): mock (this stage), cloud SaluteSpeech / Yandex SpeechKit (async API),
remote faster-whisper worker on a separate host. The application talks only to this interface,
so the engine can move off the VPS without changing jobs, storage or the API.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from copilot_api.transcription.audio import AudioFormat


class TranscriptionError(Exception):
    """Base class. Messages must never contain audio content, transcript text or credentials."""


class TranscriptionUnavailableError(TranscriptionError):
    """Temporary: engine down, quota, network. The job is retried with backoff."""


class TranscriptionRejectedError(TranscriptionError):
    """Permanent: unsupported audio, too long, corrupted file. The job fails without retry."""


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
    audio_path: Path  # normalized audio prepared by the worker (16 kHz mono FLAC/Opus)
    audio_format: AudioFormat
    language: str = "ru"
    diarize: bool = True
    expected_speakers: int | None = None
    vocabulary: tuple[str, ...] = ()  # names/terms hints where the engine supports them


class TranscriptionProvider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    async def transcribe(self, request: TranscriptionRequest) -> Transcript:
        """Blocking-free: long engines run in a worker process, never in the API event loop."""
        ...
