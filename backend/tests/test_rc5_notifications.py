"""Unit tests for RC5 notification policy, rendering, backoff and rate limiting."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from rc5_calendar_fixtures import calendar_event, calendar_response

from copilot_api.notifications.calendar_feed import CalendarSnapshot, parse_contract_payload
from copilot_api.notifications.categories import ContentMode, NotificationCategory
from copilot_api.notifications.rendering import (
    DigestData,
    RenderContext,
    clip,
    render_digest,
    render_email_deadline,
    render_event,
    render_test,
)
from copilot_api.notifications.settings_service import (
    NotificationSettings,
    NotificationSettingsUpdate,
    category_allowed,
    deferral_until,
    quiet_window_end,
)
from copilot_api.notifications.sources import EventItem
from copilot_api.notifications.worker import TelegramRateLimiter, backoff_delay

BODY = "SECRET-BODY-never-in-telegram"


def item(score: int = 92, **overrides) -> EventItem:
    values = dict(
        analysis_id=uuid4(),
        source_id=uuid4(),
        score=score,
        summary="Согласовать счет <b>поставщика</b>",
        importance_reason="Срок оплаты сегодня & штраф",
        next_step="Подписать в 1С",
        title="Счет №4512 <script>",
        source_type="yandex_email",
        source_timestamp=datetime(2026, 12, 10, 4, 15, tzinfo=UTC),
        created_at=datetime(2026, 12, 10, 4, 16, tzinfo=UTC),
    )
    values.update(overrides)
    return EventItem(**values)


def context(mode: ContentMode) -> RenderContext:
    return RenderContext(
        content_mode=mode, timezone="Asia/Yekaterinburg", web_url="https://app.test"
    )


def test_minimal_mode_has_no_message_content() -> None:
    event = item()
    text = render_event(NotificationCategory.URGENT_EMAIL, event, context(ContentMode.MINIMAL))
    assert "Срочное письмо" in text and "92/100" in text and "10.12 09:15" in text
    assert f'href="https://app.test/sources/{event.source_id}"' in text
    for private in ("Согласовать", "Срок оплаты", "Подписать", "Счет", BODY):
        assert private not in text


def test_email_deadline_respects_content_mode() -> None:
    event = item(
        deadline_at=datetime(2026, 12, 11, 9, 30, tzinfo=UTC),
        deadline_text="до 11 декабря 12:30",
    )
    minimal = render_email_deadline(event, 120, context(ContentMode.MINIMAL))
    assert "Срок из письма" in minimal and "11.12 14:30" in minimal
    assert "до 11 декабря" not in minimal and "Счет" not in minimal
    standard = render_email_deadline(event, 120, context(ContentMode.STANDARD))
    assert "до 11 декабря 12:30" in standard and "Счет" not in standard
    extended = render_email_deadline(event, 120, context(ContentMode.EXTENDED))
    assert "Счет №4512 &lt;script&gt;" in extended


def test_standard_and_extended_modes_escape_html() -> None:
    standard = render_event(
        NotificationCategory.IMPORTANT_EVENT, item(65), context(ContentMode.STANDARD)
    )
    assert "Важное событие" in standard
    assert "Согласовать счет &lt;b&gt;поставщика&lt;/b&gt;" in standard
    assert "Что сделать: Подписать в 1С" in standard
    assert "Счет" not in standard and "Почему важно" not in standard
    extended = render_event(
        NotificationCategory.IMPORTANT_EVENT, item(65), context(ContentMode.EXTENDED)
    )
    assert "Тема: Счет №4512 &lt;script&gt;" in extended
    assert "Почему важно: Срок оплаты сегодня &amp; штраф" in extended
    assert "<script>" not in extended


def test_clip_respects_telegram_limit() -> None:
    text = "\n".join("строка " * 40 for _ in range(100))
    clipped = clip(text)
    assert len(clipped) <= 4096 and clipped.endswith("…")


def test_digest_is_honest_about_calendar_and_deadlines() -> None:
    data = DigestData(
        kind="morning",
        period_label="за последние 24 часа",
        counts={"critical": 1, "high": 2, "medium": 0, "low": 3},
        top=[item(), item(70)],
        problems=[],
        calendar=CalendarSnapshot(available=False, reason="Календарь RC4 еще не объединен."),
    )
    text = render_digest(data, context(ContentMode.STANDARD))
    assert text.startswith("☀️ <b>Утренний дайджест</b>")
    assert "Новых событий: 6 (Срочно: 1, Высокий: 2, Низкий: 3)." in text
    assert "Срочных писем: 1." in text
    assert "Календарь RC4 еще не объединен" in text and "Дедлайны:" in text
    assert "встреча" not in text.lower().replace("встречи:", "")
    empty = render_digest(
        DigestData("evening", "за сегодня", {"critical": 0}, [], [], CalendarSnapshot(True)),
        context(ContentMode.MINIMAL),
    )
    assert "Новых проанализированных событий нет." in empty
    assert "Встречи: в этот период встреч нет." in empty
    assert "Ближайших дедлайнов в календаре нет." in empty


def test_agenda_titles_hidden_in_minimal_mode() -> None:
    start = datetime(2026, 12, 10, 5, 0, tzinfo=UTC)
    first = calendar_event(start)
    second = calendar_event(start + timedelta(minutes=30), summary="Звонок с банком", uid="b")
    snapshot = parse_contract_payload(
        calendar_response(first, second, deadline_event_ids=(second["event_id"],))
    )
    data = DigestData("morning", "p", {}, [], [], snapshot)
    minimal = render_digest(data, context(ContentMode.MINIMAL))
    assert "10.12 10:00–11:00 — встреча" in minimal and "Совет" not in minimal
    assert "Конфликтов расписания: 1" in minimal
    assert "Ближайшие дедлайны" in minimal
    standard = render_digest(data, context(ContentMode.STANDARD))
    assert "Совет директоров" in standard
    for text in (minimal, standard, render_digest(data, context(ContentMode.EXTENDED))):
        assert "Конфиденциальная повестка" not in text  # descriptions never leave the server


def test_test_message_mentions_mode() -> None:
    assert "минимальный" in render_test(context(ContentMode.MINIMAL))


def test_settings_validation() -> None:
    with pytest.raises(ValidationError):
        NotificationSettingsUpdate(timezone="Europe/Unknown_City")
    with pytest.raises(ValidationError):
        NotificationSettingsUpdate(quiet_hours_enabled=True, quiet_start="22:00", quiet_end="22:00")
    with pytest.raises(ValidationError):
        NotificationSettingsUpdate(morning_digest_time="24:00")
    with pytest.raises(ValidationError):
        NotificationSettingsUpdate(min_score=101)
    with pytest.raises(ValidationError):
        NotificationSettingsUpdate(content_mode="FULL")
    assert NotificationSettingsUpdate().content_mode == "MINIMAL"


def settings(**values) -> NotificationSettings:
    return NotificationSettings(timezone="Europe/Moscow", **values)


def test_quiet_hours_crossing_midnight() -> None:
    quiet = settings(quiet_hours_enabled=True, quiet_start="22:00", quiet_end="08:00")
    # 23:30 Moscow = 20:30 UTC → quiet until 08:00 Moscow next day (05:00 UTC).
    assert quiet_window_end(quiet, datetime(2026, 12, 10, 20, 30, tzinfo=UTC)) == datetime(
        2026, 12, 11, 5, 0, tzinfo=UTC
    )
    # 07:00 Moscow → until 08:00 the same day.
    assert quiet_window_end(quiet, datetime(2026, 12, 10, 4, 0, tzinfo=UTC)) == datetime(
        2026, 12, 10, 5, 0, tzinfo=UTC
    )
    assert quiet_window_end(quiet, datetime(2026, 12, 10, 9, 0, tzinfo=UTC)) is None
    day = settings(quiet_hours_enabled=True, quiet_start="13:00", quiet_end="14:00")
    assert quiet_window_end(day, datetime(2026, 12, 10, 10, 30, tzinfo=UTC)) == datetime(
        2026, 12, 10, 11, 0, tzinfo=UTC
    )


def test_mute_ending_inside_quiet_hours_waits_for_quiet_end() -> None:
    now = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)  # 21:00 Moscow
    muted = settings(
        quiet_hours_enabled=True,
        quiet_start="22:00",
        quiet_end="08:00",
        muted_until=now + timedelta(hours=2),  # 23:00 Moscow, inside quiet hours
    )
    assert deferral_until(muted, now) == datetime(2026, 12, 11, 5, 0, tzinfo=UTC)
    assert deferral_until(settings(), now) is None
    assert deferral_until(settings(muted_until=now - timedelta(minutes=1)), now) is None


def test_category_rules() -> None:
    defaults = settings()
    assert category_allowed(defaults, NotificationCategory.URGENT_EMAIL, 90)
    assert not category_allowed(defaults, NotificationCategory.IMPORTANT_EVENT, 59)
    assert not category_allowed(defaults, NotificationCategory.MORNING_DIGEST)
    assert category_allowed(
        settings(morning_digest_enabled=True), NotificationCategory.MORNING_DIGEST
    )
    assert not category_allowed(
        settings(urgent_enabled=False), NotificationCategory.URGENT_EMAIL, 99
    )
    assert not category_allowed(settings(min_score=95), NotificationCategory.URGENT_EMAIL, 90)
    assert category_allowed(
        settings(urgent_enabled=False, email_enabled=False), NotificationCategory.TEST
    )


def test_backoff_is_exponential_capped_and_jittered() -> None:
    assert backoff_delay(1, 30, 1800, lambda: 0.5) == 30
    assert backoff_delay(3, 30, 1800, lambda: 0.5) == 120
    assert backoff_delay(20, 30, 1800, lambda: 0.5) == 1800
    assert backoff_delay(2, 30, 1800, lambda: 0.0) == pytest.approx(54)
    assert backoff_delay(2, 30, 1800, lambda: 1.0) == pytest.approx(66)


@pytest.mark.asyncio
async def test_rate_limiter_spaces_global_and_per_chat_messages() -> None:
    clock = {"now": 100.0}
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(round(seconds, 3))

    limiter = TelegramRateLimiter(
        messages_per_second=10,
        per_chat_interval=1.0,
        monotonic=lambda: clock["now"],
        sleep=fake_sleep,
    )
    await limiter.acquire(1)
    await limiter.acquire(2)  # other chat: only the global 0.1 s interval
    await limiter.acquire(1)  # same chat: waits until 1 s after the first message
    assert sleeps == [0.1, 1.0]
    limiter.pause(30)
    await limiter.acquire(3)
    assert sleeps[-1] == 30.0
