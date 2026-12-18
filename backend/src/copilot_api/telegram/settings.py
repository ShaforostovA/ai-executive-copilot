from functools import lru_cache
from typing import ClassVar, Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TransportMode = Literal["disabled", "mock", "live"]


class TelegramSettings(BaseSettings):
    """RC5 settings, kept separate from core Settings to avoid conflicts with RC4.

    `bot_token` is a server-side secret: never return it from the API or log it.
    """

    model_config = SettingsConfigDict(
        env_prefix="COPILOT_TELEGRAM_",
        env_ignore_empty=True,
        env_file=".env",
        extra="ignore",
    )

    requires_bot_token: ClassVar[bool] = True
    transport: TransportMode = "disabled"
    bot_token: SecretStr | None = None
    bot_username: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
    api_base_url: AnyHttpUrl = "https://api.telegram.org"
    web_app_url: AnyHttpUrl = "http://127.0.0.1:5173"
    poll_timeout_seconds: int = Field(default=25, ge=1, le=50)
    request_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    link_token_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    pending_link_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    link_token_rate_limit_per_minute: int = Field(default=5, ge=1, le=100)
    start_attempts_per_window: int = Field(default=5, ge=1, le=100)
    start_attempt_window_seconds: int = Field(default=600, ge=10, le=86400)
    worker_interval_seconds: float = Field(default=5.0, ge=0.1, le=300)
    dispatch_batch_size: int = Field(default=50, ge=1, le=200)
    max_concurrency: int = Field(default=4, ge=1, le=16)
    max_attempts: int = Field(default=5, ge=1, le=20)
    retry_base_seconds: float = Field(default=30.0, gt=0, le=3600)
    retry_max_seconds: float = Field(default=1800.0, gt=0, le=86400)
    retry_ambiguous: bool = True
    ambiguous_retry_seconds: float = Field(default=300.0, gt=0, le=86400)
    lease_seconds: int = Field(default=60, ge=10, le=3600)
    global_messages_per_second: float = Field(default=25.0, gt=0, le=30)
    per_chat_interval_seconds: float = Field(default=1.1, ge=0, le=60)
    producer_batch_size: int = Field(default=100, ge=1, le=1000)

    @field_validator("api_base_url")
    @classmethod
    def require_https(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if value.scheme != "https":
            raise ValueError("Telegram Bot API must use HTTPS.")
        return value

    @model_validator(mode="after")
    def validate_mode(self) -> "TelegramSettings":
        if self.retry_max_seconds < self.retry_base_seconds:
            raise ValueError("Telegram retry max must be >= retry base.")
        if self.transport == "live":
            if not self.bot_username:
                raise ValueError("Live Telegram transport requires bot username.")
            if self.requires_bot_token and not self.bot_token:
                raise ValueError("Live Telegram service requires bot token.")
        return self

    @property
    def enabled(self) -> bool:
        return self.transport != "disabled"

    def web_url(self, path: str = "/") -> str:
        return str(self.web_app_url).rstrip("/") + path


class TelegramApiSettings(TelegramSettings):
    """The web API queues messages. Only the delivery service needs a bot token."""

    requires_bot_token = False


@lru_cache
def get_telegram_api_settings() -> TelegramApiSettings:
    return TelegramApiSettings()


@lru_cache
def get_telegram_settings() -> TelegramSettings:
    return TelegramSettings()


def ensure_allowed_for_environment(settings: TelegramSettings, environment: str) -> None:
    """Mock transport must never be used in production."""
    if environment == "production" and settings.transport == "mock":
        raise ValueError("Mock Telegram transport cannot be used in production.")
