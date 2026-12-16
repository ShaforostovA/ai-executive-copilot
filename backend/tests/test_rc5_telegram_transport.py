"""Contract tests for the Telegram Bot API transport (no network)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError

from copilot_api.notifications import categories
from copilot_api.notifications.categories import local_now, resolve_timezone
from copilot_api.telegram.linking import TOKEN_PATTERN, hash_link_token, telegram_user_hint
from copilot_api.telegram.settings import (
    TelegramApiSettings,
    TelegramSettings,
    ensure_allowed_for_environment,
)
from copilot_api.telegram.transport import (
    HttpTelegramTransport,
    InlineButton,
    InlineKeyboard,
    MockTelegramTransport,
    TelegramBadRequest,
    TelegramConflict,
    TelegramForbidden,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

TOKEN = "123456:SYNTHETIC-TOKEN-never-real"


def transport_with(handler) -> tuple[HttpTelegramTransport, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return HttpTelegramTransport(TOKEN, client=client), requests


def ok(result: object) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def error(code: int, description: str, parameters: dict | None = None) -> httpx.Response:
    body: dict = {"ok": False, "error_code": code, "description": description}
    if parameters:
        body["parameters"] = parameters
    return httpx.Response(code, json=body)


@pytest.mark.asyncio
async def test_send_message_uses_html_without_previews_and_keyboard() -> None:
    transport, requests = transport_with(lambda _: ok({"message_id": 42}))
    keyboard = InlineKeyboard(((InlineButton("Открыть", url="https://example.test/"),),))
    sent = await transport.send_message(1001, "<b>Привет</b>", keyboard)
    assert sent.message_id == 42
    request = requests[0]
    assert request.url.path == f"/bot{TOKEN}/sendMessage"
    assert request.url.scheme == "https"
    payload = json.loads(request.content)
    assert payload == {
        "chat_id": 1001,
        "text": "<b>Привет</b>",
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {
            "inline_keyboard": [[{"text": "Открыть", "url": "https://example.test/"}]]
        },
    }


@pytest.mark.asyncio
async def test_get_updates_requests_only_messages_and_callbacks() -> None:
    transport, requests = transport_with(lambda _: ok([{"update_id": 7}]))
    updates = await transport.get_updates(offset=7, timeout=25)
    assert updates == [{"update_id": 7}]
    payload = json.loads(requests[0].content)
    assert payload == {"timeout": 25, "allowed_updates": ["message", "callback_query"], "offset": 7}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (error(429, "Too Many Requests: retry after 17", {"retry_after": 17}), TelegramRetryAfter),
        (error(403, "Forbidden: bot was blocked by the user"), TelegramForbidden),
        (error(400, "Bad Request: chat not found"), TelegramBadRequest),
        (error(409, "Conflict: terminated by other getUpdates request"), TelegramConflict),
        (error(502, "Bad Gateway"), TelegramServerError),
        (httpx.Response(502, text="<html>gateway</html>"), TelegramServerError),
    ],
)
async def test_api_errors_are_normalised_without_token(response, expected) -> None:
    transport, _ = transport_with(lambda _: response)
    with pytest.raises(expected) as raised:
        await transport.send_message(1001, "text")
    assert TOKEN not in str(raised.value)
    assert raised.value.__cause__ is None
    if expected is TelegramRetryAfter:
        assert raised.value.retry_after == 17


@pytest.mark.asyncio
async def test_connection_errors_are_not_ambiguous_but_read_timeouts_are() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timeout", request=request)

    transport, _ = transport_with(refuse)
    with pytest.raises(TelegramNetworkError) as refused:
        await transport.send_message(1, "x")
    assert refused.value.ambiguous is False
    assert TOKEN not in str(refused.value)

    transport, _ = transport_with(timeout)
    with pytest.raises(TelegramNetworkError) as timed_out:
        await transport.send_message(1, "x")
    assert timed_out.value.ambiguous is True
    assert TOKEN not in repr(timed_out.value)


@pytest.mark.asyncio
async def test_token_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    transport, _ = transport_with(lambda _: error(400, "Bad Request"))
    with pytest.raises(TelegramBadRequest):
        await transport.send_message(1, "x")
    assert TOKEN not in caplog.text
    assert "sendMessage" in caplog.text


@pytest.mark.asyncio
async def test_message_length_and_callback_limits() -> None:
    transport = MockTelegramTransport()
    with pytest.raises(TelegramBadRequest):
        await transport.send_message(1, "")
    with pytest.raises(TelegramBadRequest):
        await transport.send_message(1, "x" * 4097)
    with pytest.raises(ValueError):
        InlineButton("x", callback_data="я" * 33).to_api()
    with pytest.raises(ValueError):
        InlineButton("x").to_api()


@pytest.mark.asyncio
async def test_mock_transport_records_and_scripts_failures() -> None:
    transport = MockTelegramTransport()
    transport.failures = [TelegramRetryAfter(3), None]
    with pytest.raises(TelegramRetryAfter):
        await transport.send_message(5, "first")
    sent = await transport.send_message(5, "second")
    assert sent.message_id == 1
    assert [message.text for message in transport.sent] == ["second"]


def test_settings_require_https_and_token_for_live() -> None:
    with pytest.raises(ValidationError):
        TelegramSettings(_env_file=None, transport="live")
    with pytest.raises(ValidationError):
        TelegramSettings(_env_file=None, api_base_url="http://api.telegram.org")
    live = TelegramSettings(
        _env_file=None, transport="live", bot_token="123:abc", bot_username="copilot_bot"
    )
    assert "123:abc" not in repr(live)
    with pytest.raises(ValueError):
        ensure_allowed_for_environment(
            TelegramSettings(_env_file=None, transport="mock"), "production"
        )
    ensure_allowed_for_environment(live, "production")


def test_link_token_helpers() -> None:
    assert TOKEN_PATTERN.fullmatch("A" * 43)
    assert not TOKEN_PATTERN.fullmatch("short")
    assert not TOKEN_PATTERN.fullmatch("A" * 42 + "!")
    assert hash_link_token("abc") == hash_link_token("abc")
    assert len(hash_link_token("abc")) == 64
    assert telegram_user_hint(123456789) == "•••6789"


def test_timezone_resolution_with_and_without_iana_database(monkeypatch) -> None:
    now = datetime(2026, 12, 10, 3, 30, tzinfo=UTC)
    assert local_now("Asia/Yekaterinburg", now).hour == 8
    with pytest.raises(ValueError):
        resolve_timezone("Mars/Olympus")

    def missing(_: str):
        raise categories.ZoneInfoNotFoundError("no tzdata")

    monkeypatch.setattr(categories, "ZoneInfo", missing)
    fallback = resolve_timezone("Asia/Yekaterinburg")
    assert fallback.utcoffset(now) == timedelta(hours=5)
    assert local_now("UTC", now).hour == 3


def test_compose_telegram_token_is_required_only_by_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("COPILOT_TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("COPILOT_TELEGRAM_BOT_USERNAME", "")
    monkeypatch.setenv("COPILOT_TELEGRAM_TRANSPORT", "disabled")
    assert not TelegramApiSettings(_env_file=None).enabled
    monkeypatch.setenv("COPILOT_TELEGRAM_TRANSPORT", "live")
    monkeypatch.setenv("COPILOT_TELEGRAM_BOT_USERNAME", "copilot_bot")
    assert TelegramApiSettings(_env_file=None).bot_token is None
    with pytest.raises(ValidationError, match="requires bot token"):
        TelegramSettings(_env_file=None)
