"""RC8 settings (own env prefix; shared core config is not modified)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from copilot_api.transcription.audio import UploadLimits


class TranscriptionSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="COPILOT_TRANSCRIPTION_", env_file=".env", extra="ignore"
    )

    # Planned: "salute_speech", "yandex_speechkit", "remote" (external compute node).
    provider: Literal["disabled", "mock", "faster_whisper"] = "disabled"
    max_upload_mb: int = Field(default=200, ge=1, le=1024)
    max_duration_minutes: int = Field(default=180, ge=1, le=480)
    # Audio is deleted right after successful transcription unless the owner keeps it longer.
    audio_retention_hours: int = Field(default=0, ge=0, le=24 * 30)
    worker_concurrency: int = Field(default=1, ge=1, le=4)
    job_timeout_minutes: int = Field(default=120, ge=5, le=600)
    work_dir: Path = Path("/tmp/copilot-transcription")  # noqa: S108 - worker-private volume
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    media_timeout_seconds: int = Field(default=900, ge=30, le=7200)
    chunk_minutes: int = Field(default=10, ge=1, le=60)
    chunk_overlap_seconds: int = Field(default=2, ge=0, le=30)
    diarization: Literal["disabled", "mock"] = "disabled"  # planned: "pyannote", "provider"

    # Local faster-whisper (optional dependency, see requirements-transcription.txt).
    whisper_model: Literal["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"] = (
        "small"
    )
    whisper_model_dir: Path | None = None  # Hugging Face cache layout
    whisper_model_path: Path | None = None  # or a plain CTranslate2 model directory
    whisper_device: Literal["auto", "cpu", "cuda"] = "auto"
    whisper_allow_download: bool = False
    whisper_allow_slow_cpu: bool = False
    whisper_reserve_mb: int = Field(default=1024, ge=0, le=16384)

    @property
    def enabled(self) -> bool:
        return self.provider != "disabled"

    def limits(self) -> UploadLimits:
        return UploadLimits(
            max_bytes=self.max_upload_mb * 1024 * 1024,
            max_duration_seconds=self.max_duration_minutes * 60,
        )

    def ensure_allowed_for_environment(self, environment: str) -> None:
        if environment != "production":
            return
        if self.provider == "mock" or self.diarization == "mock":
            raise ValueError("Mock transcription components are not allowed in production.")
        if self.whisper_allow_download:
            raise ValueError("Model downloads at runtime are not allowed in production.")


@lru_cache
def get_transcription_settings() -> TranscriptionSettings:
    return TranscriptionSettings()
