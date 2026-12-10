from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class TelegramModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TelegramLinkStatus(TelegramModel):
    status: Literal["NOT_LINKED", "PENDING", "ACTIVE"]
    transport: Literal["disabled", "mock", "live"]
    bot_username: str | None
    telegram_username: str | None
    telegram_user_hint: str | None
    requested_at: AwareDatetime | None
    pending_expires_at: AwareDatetime | None
    linked_at: AwareDatetime | None


class TelegramLinkToken(TelegramModel):
    token: str
    deep_link: str | None
    command: str
    expires_at: datetime


class MockStartRequest(TelegramModel):
    token: str = Field(min_length=1, max_length=128)
    telegram_user_id: int = Field(ge=1, le=9_999_999_999)
    username: str | None = Field(default=None, max_length=64)


class MockStartResponse(TelegramModel):
    reply: str


class MockMessage(TelegramModel):
    message_id: int
    text: str
    sent_at: AwareDatetime
