"""Telegram Bot API transport.

Only a handful of Bot API methods are needed, so a thin `httpx` client is used instead of a
framework (see docs/architecture/TELEGRAM_INTEGRATION.md, R2). The bot token is part of every
request URL, therefore URLs, request objects and raw `httpx` exceptions are never logged or
re-raised: errors are normalised into the classes below with safe messages only.
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.telegram.models import TelegramMockMessage

logger = logging.getLogger(__name__)

_TOKEN_IN_TEXT = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


class RedactTelegramTokenFilter(logging.Filter):
    """httpx logs full request URLs at INFO level; Bot API URLs contain the bot token."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if _TOKEN_IN_TEXT.search(message):
            record.msg = _TOKEN_IN_TEXT.sub("bot<redacted>", message)
            record.args = None
        return True


def install_token_redaction() -> None:
    for name in ("httpx", "httpcore"):
        target = logging.getLogger(name)
        if not any(isinstance(item, RedactTelegramTokenFilter) for item in target.filters):
            target.addFilter(RedactTelegramTokenFilter())


install_token_redaction()

MAX_MESSAGE_LENGTH = 4096
MAX_CALLBACK_DATA_BYTES = 64


class TelegramError(Exception):
    """Base Telegram transport error with a safe message (no token, no URL)."""


class TelegramRetryAfter(TelegramError):
    def __init__(self, retry_after: float) -> None:
        super().__init__(f"Telegram rate limit; retry after {retry_after:g} s.")
        self.retry_after = retry_after


class TelegramForbidden(TelegramError):
    """The bot was blocked by the user or cannot write to the chat."""


class TelegramBadRequest(TelegramError):
    """Permanent request error (chat not found, invalid markup, message too long)."""


class TelegramConflict(TelegramError):
    """getUpdates conflict: webhook set or another poller is running."""


class TelegramNetworkError(TelegramError):
    """Transport failure. `ambiguous` means the request may have been delivered."""

    def __init__(self, message: str, *, ambiguous: bool) -> None:
        super().__init__(message)
        self.ambiguous = ambiguous


class TelegramServerError(TelegramError):
    """Telegram returned 5xx: the message was not accepted, retry later."""


@dataclass(frozen=True)
class SentMessage:
    message_id: int
    chat_id: int


@dataclass(frozen=True)
class InlineButton:
    text: str
    callback_data: str | None = None
    url: str | None = None

    def to_api(self) -> dict[str, str]:
        if (self.callback_data is None) == (self.url is None):
            raise ValueError("Inline button needs exactly one of callback_data or url.")
        if self.callback_data is not None:
            if not 1 <= len(self.callback_data.encode()) <= MAX_CALLBACK_DATA_BYTES:
                raise ValueError("callback_data must be 1-64 bytes.")
            return {"text": self.text, "callback_data": self.callback_data}
        return {"text": self.text, "url": self.url or ""}


@dataclass(frozen=True)
class InlineKeyboard:
    rows: tuple[tuple[InlineButton, ...], ...] = field(default_factory=tuple)

    def to_api(self) -> dict[str, Any]:
        return {"inline_keyboard": [[button.to_api() for button in row] for row in self.rows]}


class TelegramTransport(Protocol):
    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> SentMessage: ...

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> None: ...

    async def answer_callback_query(
        self, callback_query_id: str, text: str | None = None
    ) -> None: ...

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]: ...

    async def is_chat_admin(self, chat_id: int, user_id: int) -> bool: ...

    async def get_me(self) -> dict[str, Any]: ...

    async def set_my_commands(self, commands: list[tuple[str, str]]) -> None: ...


def _check_text(text: str) -> None:
    if not 1 <= len(text) <= MAX_MESSAGE_LENGTH:
        raise TelegramBadRequest("Message text must be 1-4096 characters.")


class HttpTelegramTransport:
    """Bot API over HTTPS. One instance per process; call `aclose()` on shutdown."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 10.0,
        poll_timeout_seconds: int = 25,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not token:
            raise ValueError("Telegram bot token is required.")
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._poll_timeout = poll_timeout_seconds
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> Any:
        url = f"{self._base_url}/bot{self._token}/{method}"
        try:
            response = await self._client.post(
                url,
                json=payload,
                timeout=timeout if timeout is not None else self._timeout,
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            # The request never reached Telegram.
            raise TelegramNetworkError(
                f"{method}: connection failed ({type(error).__name__}).", ambiguous=False
            ) from None
        except httpx.TransportError as error:
            # Read timeout / reset after sending: Telegram may have processed the request.
            raise TelegramNetworkError(
                f"{method}: transport error ({type(error).__name__}).", ambiguous=True
            ) from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            if response.status_code >= 500:
                raise TelegramServerError(f"{method}: HTTP {response.status_code}.")
            raise TelegramBadRequest(f"{method}: invalid response (HTTP {response.status_code}).")
        if body.get("ok") is True:
            return body.get("result")
        code = int(body.get("error_code") or response.status_code)
        description = str(body.get("description") or "")[:200]
        parameters = body.get("parameters") or {}
        logger.warning("Telegram %s failed: error_code=%s", method, code)
        if code == 429:
            retry_after = float(parameters.get("retry_after") or 1)
            raise TelegramRetryAfter(retry_after)
        if code == 403:
            raise TelegramForbidden(f"{method}: forbidden.")
        if code == 409:
            raise TelegramConflict(f"{method}: conflict.")
        if code >= 500:
            raise TelegramServerError(f"{method}: HTTP {code}.")
        raise TelegramBadRequest(f"{method}: {description or 'bad request'}")

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> SentMessage:
        _check_text(text)
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if keyboard is not None:
            payload["reply_markup"] = keyboard.to_api()
        result = await self._call("sendMessage", payload)
        return SentMessage(message_id=int(result["message_id"]), chat_id=chat_id)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> None:
        _check_text(text)
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if keyboard is not None:
            payload["reply_markup"] = keyboard.to_api()
        await self._call("editMessageText", payload)

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        await self._call("answerCallbackQuery", payload)

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload, timeout=timeout + self._timeout)
        return list(result or [])

    async def is_chat_admin(self, chat_id: int, user_id: int) -> bool:
        result = await self._call("getChatMember", {"chat_id": chat_id, "user_id": user_id})
        return result.get("status") in ("administrator", "creator")

    async def get_me(self) -> dict[str, Any]:
        return dict(await self._call("getMe", {}))

    async def set_my_commands(self, commands: list[tuple[str, str]]) -> None:
        await self._call(
            "setMyCommands",
            {"commands": [{"command": name, "description": text} for name, text in commands]},
        )


@dataclass
class MockOutgoing:
    chat_id: int
    text: str
    keyboard: dict[str, Any] | None
    message_id: int
    sent_at: datetime


class MockTelegramTransport:
    async def is_chat_admin(self, chat_id: int, user_id: int) -> bool:
        return False

    """Records outgoing messages instead of calling Telegram.

    `failures` lets tests script errors: each `send_message` pops the next item and raises it
    when it is an exception. With `session_factory` messages are also persisted to
    `telegram_mock_messages` so that the local demo UI can display them.
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.session_factory = session_factory
        self.clock = clock
        self.sent: list[MockOutgoing] = []
        self.edited: list[MockOutgoing] = []
        self.callback_answers: list[tuple[str, str | None]] = []
        self.failures: list[BaseException | None] = []
        self.updates: list[dict[str, Any]] = []
        self.commands: list[tuple[str, str]] = []
        self._next_id = 1

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> SentMessage:
        _check_text(text)
        if self.failures:
            failure = self.failures.pop(0)
            if failure is not None:
                raise failure
        markup = keyboard.to_api() if keyboard is not None else None
        message_id = self._next_id
        if self.session_factory is not None:
            async with self.session_factory() as session:
                record = TelegramMockMessage(chat_id=chat_id, text=text, reply_markup=markup)
                session.add(record)
                await session.commit()
                message_id = int(record.id)
        self._next_id = max(self._next_id, message_id) + 1
        self.sent.append(MockOutgoing(chat_id, text, markup, message_id, self.clock()))
        return SentMessage(message_id=message_id, chat_id=chat_id)

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: InlineKeyboard | None = None,
    ) -> None:
        _check_text(text)
        markup = keyboard.to_api() if keyboard is not None else None
        self.edited.append(MockOutgoing(chat_id, text, markup, message_id, self.clock()))

    async def answer_callback_query(self, callback_query_id: str, text: str | None = None) -> None:
        self.callback_answers.append((callback_query_id, text))

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict[str, Any]]:
        pending = [
            update
            for update in self.updates
            if offset is None or int(update["update_id"]) >= offset
        ]
        self.updates = pending
        return list(pending)

    async def get_me(self) -> dict[str, Any]:
        return {"id": 1, "is_bot": True, "username": "copilot_mock_bot"}

    async def set_my_commands(self, commands: list[tuple[str, str]]) -> None:
        self.commands = list(commands)

    async def aclose(self) -> None:
        return None
