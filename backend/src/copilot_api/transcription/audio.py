"""Upload validation for meeting recordings: format by content (magic bytes), size and name.

The declared MIME type and the file extension are hints only; the container is identified from
the first bytes. Duration and codec are verified later by the worker (ffprobe in an isolated
process), because parsing media is the risky part and must not happen in the API process.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePath

HEAD_BYTES = 64


class AudioFormat(StrEnum):
    WAV = "wav"
    MP3 = "mp3"
    M4A = "m4a"
    OGG = "ogg"  # Ogg Opus / Ogg Vorbis
    FLAC = "flac"
    WEBM = "webm"  # browser MediaRecorder output (Opus in WebM)


EXTENSIONS: dict[str, AudioFormat] = {
    ".wav": AudioFormat.WAV,
    ".mp3": AudioFormat.MP3,
    ".m4a": AudioFormat.M4A,
    ".mp4": AudioFormat.M4A,
    ".aac": AudioFormat.M4A,
    ".ogg": AudioFormat.OGG,
    ".oga": AudioFormat.OGG,
    ".opus": AudioFormat.OGG,
    ".flac": AudioFormat.FLAC,
    ".webm": AudioFormat.WEBM,
}
# MP4 brands of audio files written by phones, Zoom/Telemost exports and recorders.
M4A_BRANDS = {b"M4A ", b"M4B ", b"mp42", b"mp41", b"isom", b"iso2", b"dash", b"3gp4", b"3gp5"}


class AudioValidationError(ValueError):
    """Upload rejected before any processing. `code` maps to the API error contract."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class UploadLimits:
    max_bytes: int = 200 * 1024 * 1024
    max_duration_seconds: int = 3 * 60 * 60
    allowed_formats: frozenset[AudioFormat] = frozenset(AudioFormat)


def detect_format(head: bytes) -> AudioFormat | None:
    """Identify the container from the first bytes; None when it is not a supported audio file."""
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return AudioFormat.WAV
    if head[:4] == b"fLaC":
        return AudioFormat.FLAC
    if head[:4] == b"OggS":
        return AudioFormat.OGG
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return AudioFormat.WEBM
    if len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in M4A_BRANDS:
        return AudioFormat.M4A
    if head[:3] == b"ID3":
        return AudioFormat.MP3
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        version = (head[1] >> 3) & 0b11
        layer = (head[1] >> 1) & 0b11
        if version != 0b01 and layer == 0b01:  # MPEG 1/2/2.5, Layer III
            return AudioFormat.MP3
    return None


def safe_display_name(filename: str | None) -> str:
    """Name shown in the UI only; storage always uses a random server-side key."""
    name = PurePath((filename or "").replace("\\", "/")).name.strip()
    cleaned = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"/|?*')
    return cleaned[:120] or "recording"


def validate_upload(
    filename: str | None,
    head: bytes,
    size_bytes: int,
    limits: UploadLimits,
) -> AudioFormat:
    """Validate what can be checked without decoding audio. Raises AudioValidationError."""
    if size_bytes <= 0:
        raise AudioValidationError("empty_file", "The file is empty.")
    if size_bytes > limits.max_bytes:
        raise AudioValidationError("file_too_large", "The file exceeds the upload limit.")
    detected = detect_format(head[:HEAD_BYTES])
    if detected is None or detected not in limits.allowed_formats:
        raise AudioValidationError("unsupported_format", "Unsupported or unrecognized audio.")
    suffix = PurePath((filename or "").lower()).suffix
    claimed = EXTENSIONS.get(suffix)
    if suffix and claimed is None:
        raise AudioValidationError("unsupported_format", "Unsupported file extension.")
    if claimed is not None and claimed != detected:
        raise AudioValidationError("format_mismatch", "File content does not match its extension.")
    return detected


def validate_duration(duration_seconds: float, limits: UploadLimits) -> None:
    """Called by the worker after ffprobe; the API cannot know the duration in advance."""
    if duration_seconds <= 0:
        raise AudioValidationError("no_audio", "The recording contains no audio stream.")
    if duration_seconds > limits.max_duration_seconds:
        raise AudioValidationError("too_long", "The recording exceeds the duration limit.")


def pcm_bytes_per_hour(sample_rate: int = 16_000, channels: int = 1, sample_bytes: int = 2) -> int:
    """Size of normalized PCM audio, used for disk planning (16 kHz mono 16-bit ≈ 115 MB/h)."""
    return sample_rate * channels * sample_bytes * 3600
