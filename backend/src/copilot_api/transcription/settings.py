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

    provider: Literal["disabled", "mock", "faster_whisper", "speechkit"] = "disabled"
    speechkit_daily_chunks: int = Field(default=0, ge=0, le=5000)
    speechkit_org_daily_chunks: int = Field(default=0, ge=0, le=50000)
    max_upload_mb: int = Field(default=200, ge=1, le=1024)
    max_duration_minutes: int = Field(default=180, ge=1, le=480)
    # Audio retention offered before consent (RC8.2): delete right after processing, keep for
    # playback for `playback_retention_hours`, or a custom period up to `max_retention_hours`.
    audio_retention_hours: int = Field(default=0, ge=0, le=24 * 30)  # RC8.1 CLI default
    playback_retention_hours: int = Field(default=72, ge=1, le=24 * 30)
    max_retention_hours: int = Field(default=24 * 30, ge=1, le=24 * 30)
    failed_audio_retention_hours: int = Field(default=72, ge=0, le=24 * 30)  # for manual retry
    consent_text_version: str = "2026-12-14"
    # Storage shared by the API (uploads, playback) and the worker; never under the web root.
    storage_dir: Path = Path("var/meetings")
    storage_min_free_percent: int = Field(default=10, ge=0, le=90)
    owner_quota_mb: int = Field(default=2048, ge=1, le=1024 * 1024)
    max_active_uploads: int = Field(default=2, ge=1, le=20)  # per owner, not finished jobs
    creates_per_hour: int = Field(default=10, ge=1, le=1000)
    upload_stale_minutes: int = Field(default=30, ge=1, le=24 * 60)  # abandoned PUT lock
    upload_abandon_hours: int = Field(default=24, ge=1, le=24 * 30)  # UPLOADING never finished
    # Queue (PostgresJobSource).
    max_attempts: int = Field(default=3, ge=1, le=10)
    lease_seconds: int = Field(default=120, ge=10, le=3600)
    heartbeat_seconds: int = Field(default=15, ge=1, le=600)
    poll_seconds: float = Field(default=5.0, ge=0.1, le=300)
    retry_base_seconds: int = Field(default=30, ge=1, le=3600)
    retry_max_seconds: int = Field(default=1800, ge=1, le=86_400)
    # "subprocess": each job runs in a child process that the worker kills on cancel/timeout
    # (hard stop even inside faster-whisper); "inprocess" only for tests and debugging.
    isolation: Literal["subprocess", "inprocess"] = "subprocess"
    minutes_extractor: Literal["mock", "none", "gigachat"] = "mock"
    minutes_max_chunk_chars: int = Field(default=24_000, ge=2_000, le=100_000)
    minutes_max_chunks: int = Field(default=8, ge=1, le=32)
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
    whisper_beam_size: int = Field(default=1, ge=1, le=10)
    whisper_vad_filter: bool = True
    whisper_allow_download: bool = False
    whisper_allow_slow_cpu: bool = False
    whisper_reserve_mb: int = Field(default=1024, ge=0, le=16384)

    @property
    def owner_quota_bytes(self) -> int:
        return self.owner_quota_mb * 1024 * 1024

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
        if (
            self.provider == "mock"
            or self.diarization == "mock"
            or self.minutes_extractor == "mock"
        ):
            raise ValueError("Mock transcription components are not allowed in production.")
        if self.whisper_allow_download:
            raise ValueError("Model downloads at runtime are not allowed in production.")


@lru_cache
def get_transcription_settings() -> TranscriptionSettings:
    return TranscriptionSettings()
