"""RC8 settings (own env prefix; shared core config is not modified at the design stage)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from copilot_api.transcription.audio import UploadLimits


class TranscriptionSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="COPILOT_TRANSCRIPTION_", env_file=".env", extra="ignore"
    )

    # Planned providers: "salute_speech", "yandex_speechkit", "whisper_remote" (separate host).
    provider: Literal["disabled", "mock"] = "disabled"
    max_upload_mb: int = Field(default=200, ge=1, le=1024)
    max_duration_minutes: int = Field(default=180, ge=1, le=480)
    # Audio is deleted right after successful transcription unless the owner keeps it longer.
    audio_retention_hours: int = Field(default=0, ge=0, le=24 * 30)
    worker_concurrency: int = Field(default=1, ge=1, le=4)
    job_timeout_minutes: int = Field(default=120, ge=5, le=600)

    @property
    def enabled(self) -> bool:
        return self.provider != "disabled"

    def limits(self) -> UploadLimits:
        return UploadLimits(
            max_bytes=self.max_upload_mb * 1024 * 1024,
            max_duration_seconds=self.max_duration_minutes * 60,
        )

    def ensure_allowed_for_environment(self, environment: str) -> None:
        if self.provider == "mock" and environment == "production":
            raise ValueError("The mock transcription provider is not allowed in production.")


@lru_cache
def get_transcription_settings() -> TranscriptionSettings:
    return TranscriptionSettings()
