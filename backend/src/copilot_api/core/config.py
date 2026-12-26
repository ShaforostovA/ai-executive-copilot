from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="COPILOT_",
        env_file=".env",
        extra="ignore",
    )

    @property
    def managed_stt(self):
        from copilot_api.transcription.settings import TranscriptionSettings

        return TranscriptionSettings().provider

    @property
    def managed_telegram(self):
        from copilot_api.telegram.settings import TelegramApiSettings

        return TelegramApiSettings().transport == "live"

    deployment_profile: Literal["legacy", "lite", "standard", "full", "compute"] = "legacy"
    host_metrics_path: Path = Path("/run/copilot/metrics.json")
    module_limits: dict[str, dict[str, int]] = {}
    os_reserve_mib: int = Field(default=768, ge=512)
    disk_reserve_mib: int = Field(default=3072, ge=1024)
    app_name: str = "AI Executive Co-pilot API"
    app_version: str = "0.1.0"
    environment: Literal["development", "test", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    database_url: SecretStr = "postgresql+asyncpg://copilot:replace_with_random_local_password@127.0.0.1:5432/copilot"  # gitleaks:allow
    database_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    use_demo_repository: bool = False
    session_cookie_name: str = "copilot_session"
    session_cookie_secure: bool = True
    session_ttl_minutes: int = Field(default=480, ge=5, le=10080)
    demo_seed_password: SecretStr | None = None
    allowed_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://testserver"
    trusted_proxy_ips: str = "127.0.0.1,testclient"
    login_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    session_cleanup_interval_seconds: int = Field(default=300, ge=30, le=86400)
    credential_encryption_key: SecretStr | None = None
    yandex_relay: bool = False
    yandex_imap_host: str = "imap.yandex.com"
    yandex_imap_port: int = Field(default=993, ge=1, le=65535)
    yandex_allowed_folders: str = "INBOX"
    yandex_verify_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    yandex_auto_sync_enabled: bool = False
    yandex_auto_sync_interval_seconds: int = Field(default=300, ge=30, le=86400)
    yandex_auto_sync_batch_size: int = Field(default=50, ge=1, le=50)
    yandex_auto_sync_max_concurrent: int = Field(default=2, ge=1, le=4)
    yandex_auto_sync_retry_base_seconds: float = Field(default=30.0, gt=0, le=3600)
    yandex_auto_sync_retry_max_seconds: float = Field(default=1800.0, gt=0, le=86400)
    calendar_caldav_base_url: AnyHttpUrl = "https://caldav.yandex.ru"
    calendar_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    calendar_verify_rate_limit_attempts: int = Field(default=5, ge=1, le=100)
    calendar_default_timezone: str = "Europe/Moscow"
    calendar_sync_past_days: int = Field(default=7, ge=0, le=30)
    calendar_sync_future_days: int = Field(default=60, ge=1, le=366)
    calendar_write_enabled: bool = False
    calendar_auto_sync_enabled: bool = False
    calendar_auto_sync_interval_seconds: int = Field(default=300, ge=30, le=86400)
    calendar_auto_sync_max_concurrent: int = Field(default=2, ge=1, le=4)
    calendar_auto_sync_retry_base_seconds: float = Field(default=30.0, gt=0, le=3600)
    calendar_auto_sync_retry_max_seconds: float = Field(default=1800.0, gt=0, le=86400)

    gigachat_enabled: bool = False
    ai_usage_dir: Path | None = None
    pilot_budget_dir: Path | None = None
    pilot_oauth: int = Field(default=0, ge=0)
    pilot_completions: int = Field(default=0, ge=0)
    pilot_embeddings: int = Field(default=0, ge=0)
    gigachat_credentials: SecretStr | None = None
    gigachat_requests_per_minute: int = Field(default=3, ge=1, le=100)
    gigachat_daily_request_limit: int = Field(default=20, ge=1, le=10000)
    gigachat_scope: Literal[
        "GIGACHAT_API_PERS",
        "GIGACHAT_API_B2B",
        "GIGACHAT_API_CORP",
    ] = "GIGACHAT_API_PERS"
    gigachat_model: str = Field(default="GigaChat-2", min_length=1)
    gigachat_embedding_model: str = Field(default="Embeddings", min_length=1)
    gigachat_embedding_dimension: int | None = Field(default=None, ge=1)
    gigachat_embedding_daily_request_limit: int = Field(default=100, ge=1, le=10000)
    gigachat_embedding_budget_path: Path | None = None
    gigachat_embedding_batch_size: int = Field(default=32, ge=1, le=128)
    gigachat_embedding_max_concurrent: int = Field(default=2, ge=1, le=4)
    gigachat_embedding_max_attempts: int = Field(default=3, ge=1, le=5)
    gigachat_embedding_retry_base_seconds: float = Field(default=0.2, gt=0, le=60)
    gigachat_embedding_retry_max_seconds: float = Field(default=2.0, gt=0, le=300)
    gigachat_oauth_url: AnyHttpUrl = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_chat_url: AnyHttpUrl = "https://api.giga.chat/v1/chat/completions"
    gigachat_embeddings_url: AnyHttpUrl = "https://api.giga.chat/v1/embeddings"
    gigachat_ca_bundle: Path | None = None
    gigachat_temperature: float = Field(default=0.1, ge=0, le=2)
    gigachat_top_p: float = Field(default=1.0, ge=0, le=1)
    gigachat_max_tokens: int = Field(default=1024, ge=1)
    gigachat_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    qdrant_url: AnyHttpUrl = "http://127.0.0.1:6333"
    qdrant_collection: str = "copilot_semantic"
    qdrant_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    qdrant_max_concurrent: int = Field(default=2, ge=1, le=4)
    semantic_enabled: bool = False
    semantic_index_worker_enabled: bool = False
    semantic_reconcile_on_startup: bool = False
    semantic_embedding_provider: Literal["gigachat", "e5_small"] = "gigachat"
    semantic_e5_model_name: str = Field(default="intfloat/multilingual-e5-small", min_length=1)
    semantic_e5_model_revision: str = Field(
        default="614241f622f53c4eeff9890bdc4f31cfecc418b3",
        min_length=1,
    )
    semantic_e5_model_dimension: int = Field(default=384, gt=0)
    semantic_e5_index_schema_version: int = Field(default=1, ge=1)
    semantic_e5_device: str = "cpu"
    semantic_e5_allow_download: bool = False
    semantic_e5_batch_size: int = Field(default=8, ge=1, le=64)
    semantic_e5_threads: int = Field(default=1, ge=1, le=4)
    semantic_use_mock_providers: bool = False
    semantic_min_score: float = Field(default=0.15, ge=-1.0, le=1.0)
    semantic_max_segment_chars: int = Field(default=1200, ge=100, le=12000)
    semantic_overlap_chars: int = Field(default=200, ge=0, le=6000)
    assistant_enabled: bool = False
    assistant_use_mock_provider: bool = False
    assistant_max_context_chars: int = Field(default=12000, ge=1000, le=50000)
    assistant_max_history_chars: int = Field(default=2000, ge=0, le=10000)
    assistant_max_document_chars: int = Field(default=2400, ge=200, le=12000)
    assistant_max_output_tokens: int = Field(default=700, ge=100, le=4096)
    assistant_conversation_ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    assistant_max_conversations: int = Field(default=100, ge=1, le=10000)
    assistant_max_messages_per_conversation: int = Field(default=50, ge=2, le=500)
    gigachat_token_refresh_skew_seconds: int = Field(default=30, ge=0)
    live_acceptance_completion_limit: int | None = Field(default=None, ge=1)
    live_acceptance_completion_counter_path: Path = (
        Path.home() / ".copilot-live-acceptance" / "completion-counter.json"
    )

    @property
    def allowed_origin_set(self) -> set[str]:
        return {origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()}

    @property
    def allowed_folder_set(self) -> set[str]:
        return {
            folder.strip() for folder in self.yandex_allowed_folders.split(",") if folder.strip()
        }

    @field_validator("gigachat_ca_bundle", "gigachat_embedding_budget_path", mode="before")
    @classmethod
    def empty_path_uses_default(cls, value: str | None) -> str | None:
        return None if value == "" else value

    @field_validator(
        "gigachat_oauth_url",
        "gigachat_chat_url",
        "gigachat_embeddings_url",
        "calendar_caldav_base_url",
    )
    @classmethod
    def require_https(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.scheme != "https":
            raise ValueError("GigaChat endpoints must use HTTPS.")
        return value

    @model_validator(mode="after")
    def validate_runtime_mode(self) -> "Settings":
        if self.yandex_auto_sync_retry_max_seconds < self.yandex_auto_sync_retry_base_seconds:
            raise ValueError("Yandex auto sync retry max must be >= retry base.")
        if self.calendar_auto_sync_retry_max_seconds < self.calendar_auto_sync_retry_base_seconds:
            raise ValueError("Calendar auto sync retry max must be >= retry base.")
        if self.gigachat_embedding_retry_max_seconds < self.gigachat_embedding_retry_base_seconds:
            raise ValueError("Embedding retry max must be >= retry base.")
        if self.semantic_overlap_chars >= self.semantic_max_segment_chars // 2:
            raise ValueError("Semantic overlap must be less than half the segment size.")
        if self.assistant_enabled and not self.semantic_enabled:
            raise ValueError("AI assistant requires semantic search to be enabled.")
        if self.semantic_index_worker_enabled and not self.semantic_enabled:
            raise ValueError("Semantic indexing worker requires semantic search to be enabled.")
        if self.semantic_reconcile_on_startup and not self.semantic_enabled:
            raise ValueError("Startup reconciliation requires semantic search to be enabled.")
        if self.semantic_reconcile_on_startup and not self.semantic_use_mock_providers:
            raise ValueError(
                "Automatic startup reconciliation is restricted to mock embeddings; "
                "use the explicit per-owner reconciliation API for external providers."
            )
        if self.environment == "production" and self.semantic_embedding_provider == "e5_small":
            raise ValueError("E5 embeddings are development/test only and must not run on the VPS.")
        if self.environment == "production" and self.semantic_e5_allow_download:
            raise ValueError("Embedding model downloads are forbidden in production.")
        if self.environment == "production" and self.semantic_use_mock_providers:
            raise ValueError("Mock semantic providers cannot be enabled in production.")
        if self.environment == "production" and self.assistant_use_mock_provider:
            raise ValueError("Mock assistant provider cannot be enabled in production.")
        if self.environment == "production" and self.use_demo_repository:
            raise ValueError("DEMO repository cannot be enabled in production.")
        if self.environment == "production" and not self.session_cookie_secure:
            raise ValueError("Secure session cookies are required in production.")
        if self.environment == "production" and self.live_acceptance_completion_limit is not None:
            raise ValueError("Live acceptance completion limit is development/test only.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
