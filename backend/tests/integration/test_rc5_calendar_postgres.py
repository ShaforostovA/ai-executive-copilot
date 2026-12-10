# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""RC5 calendar notifications on PostgreSQL with RC4-contract mock fixtures and mock Telegram.

Covers upcoming meetings, deadlines, schedule conflicts, calendar data in digests, no repeats per
occurrence, and update/cancel of notifications when an event changes. No CalDAV, no real Telegram.
"""

import zoneinfo
from datetime import UTC, datetime, timedelta

import pytest
from rc5_calendar_fixtures import calendar_event, calendar_response
from rc5_support import (  # noqa: F401
    add_analysis,
    add_connection,
    create_owner,
    database_url,
    rc5_migrated,
    session_factory,
)
from sqlalchemy import delete, select
from test_rc5_outbox_postgres import TELEGRAM, Clock, client_for, link_owner

from copilot_api.infrastructure.database.models import AnalysisResult
from copilot_api.notifications.calendar_feed import FixtureCalendarFeed
from copilot_api.notifications.settings_service import (
    NotificationSettingsService,
    NotificationSettingsUpdate,
)
from copilot_api.notifications.worker import (
    NotificationDispatcher,
    NotificationWorker,
    TelegramRateLimiter,
)
from copilot_api.telegram.bot import BotService
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.models import NotificationOutbox
from copilot_api.telegram.transport import MockTelegramTransport

pytestmark = pytest.mark.asyncio


def calendar_stack(factory, feed: FixtureCalendarFeed, clock: Clock | None = None):
    transport = MockTelegramTransport()
    clock = clock or Clock()

    async def no_sleep(seconds: float) -> None:
        return None

    dispatcher = NotificationDispatcher(
        factory,
        transport,
        TELEGRAM,
        calendar=feed,
        clock=clock,
        jitter=lambda: 0.5,
        limiter=TelegramRateLimiter(30, 0, sleep=no_sleep),
    )
    return NotificationWorker(factory, dispatcher, TELEGRAM, clock=clock), transport, clock


async def save_settings(factory, owner, **values) -> None:
    async with factory() as session:
        await NotificationSettingsService(session).save(
            owner.organization_id,
            owner.user_id,
            NotificationSettingsUpdate(urgent_enabled=False, email_enabled=False, **values),
        )


async def rows(factory, category: str | None = None) -> list[NotificationOutbox]:
    query = select(NotificationOutbox).order_by(NotificationOutbox.created_at)
    if category:
        query = query.where(NotificationOutbox.category == category)
    async with factory() as session:
        return list((await session.execute(query)).scalars().all())


async def linked_owner(factory):
    owner = await create_owner(factory)
    await link_owner(factory, owner)
    await save_settings(factory, owner)
    return owner


def moved(event: dict, start: datetime, minutes: int = 60) -> dict:
    return {
        **event,
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=minutes)).isoformat(),
    }


async def test_upcoming_meeting_reminded_once_per_occurrence(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    weekly = "weekly@yandex.ru"
    first = calendar_event(clock.now + timedelta(minutes=40), uid=weekly)
    second = calendar_event(clock.now + timedelta(days=1, minutes=40), uid=weekly)
    all_day = calendar_event(clock.now + timedelta(minutes=5), uid="holiday", all_day=True)
    feed.set(owner.organization_id, owner.user_id, calendar_response(first, second, all_day))

    assert await worker.run_cycle() == (0, 0)  # 40 min > default 15 min lead
    clock.advance(minutes=30)
    assert await worker.run_cycle() == (1, 1)
    text = transport.sent[0].text
    assert "Встреча через 10 мин" in text and "Совет директоров" not in text  # MINIMAL
    assert "Конфиденциальная повестка" not in text
    for _ in range(3):
        clock.advance(minutes=2)
        assert await worker.run_cycle() == (0, 0)  # same occurrence, never repeated

    clock.advance(days=1)  # next occurrence of the recurring event
    assert await worker.run_cycle() == (1, 1)
    keys = [row.dedup_key for row in await rows(session_factory, "MEETING")]
    assert len(keys) == len(set(keys)) == 2


async def test_meeting_lead_time_is_configurable(session_factory) -> None:
    owner = await linked_owner(session_factory)
    await save_settings(session_factory, owner, meeting_lead_minutes=60)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(calendar_event(clock.now + timedelta(minutes=50))),
    )
    assert await worker.run_cycle() == (1, 1)
    assert "Встреча через 50 мин" in transport.sent[0].text


async def test_rescheduled_before_delivery_cancels_and_replaces(session_factory) -> None:
    owner = await linked_owner(session_factory)
    await save_settings(
        session_factory,
        owner,
        quiet_hours_enabled=True,
        quiet_start="00:00",
        quiet_end="23:59",
        timezone="Europe/Moscow",
    )
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    event = calendar_event(clock.now + timedelta(minutes=10))
    feed.set(owner.organization_id, owner.user_id, calendar_response(event))
    await worker.run_cycle()
    assert transport.sent == []  # deferred by quiet hours
    (queued,) = await rows(session_factory, "MEETING")
    assert queued.status == "DEFERRED"

    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(moved(event, clock.now + timedelta(minutes=12))),
    )
    clock.advance(minutes=1)
    await worker.produce()
    old, new = await rows(session_factory, "MEETING")
    assert (old.status, old.last_error) == ("CANCELLED", "source_changed")
    assert new.status == "PENDING" and new.dedup_key != old.dedup_key

    feed.set(owner.organization_id, owner.user_id, calendar_response())  # event deleted
    await worker.produce()
    assert {row.status for row in await rows(session_factory, "MEETING")} == {"CANCELLED"}
    assert transport.sent == []


async def test_dispatcher_revalidates_claimed_calendar_row(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    event = calendar_event(clock.now + timedelta(minutes=10))
    feed.set(owner.organization_id, owner.user_id, calendar_response(event))
    assert await worker.produce() == 1
    # Event cancelled between producing and sending: RC4 drops CANCELLED events from the window.
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(dict(event, status="CANCELLED")),
    )
    assert await worker.dispatcher.run_once() == 1
    (row,) = await rows(session_factory, "MEETING")
    assert (row.status, row.last_error) == ("CANCELLED", "source_changed")
    assert transport.sent == []


async def test_sent_reminder_is_edited_when_event_cancelled_or_moved(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    meeting = calendar_event(clock.now + timedelta(minutes=10))
    deadline = calendar_event(clock.now + timedelta(hours=30), uid="report", summary="Сдать отчет")
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(meeting, deadline, deadline_event_ids=(deadline["event_id"],)),
    )
    assert await worker.run_cycle() == (2, 2)
    assert {row.category for row in await rows(session_factory)} == {"MEETING", "DEADLINE"}

    later = moved(deadline, clock.now + timedelta(hours=50))
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(later, deadline_event_ids=(later["event_id"],)),
    )
    assert await worker.run_cycle() == (1, 1)  # new deadline version; meeting cancelled
    assert "(срок изменен)" in transport.sent[-1].text
    edits = {item.message_id: item.text for item in transport.edited}
    meeting_row = (await rows(session_factory, "MEETING"))[0]
    first_deadline = (await rows(session_factory, "DEADLINE"))[0]
    assert "отменено" in edits[meeting_row.telegram_message_id]
    assert "изменилось" in edits[first_deadline.telegram_message_id]
    assert meeting_row.payload["outdated"] == "cancelled"

    assert await worker.run_cycle() == (0, 0)
    assert len(transport.edited) == 2  # edited once, never again


async def test_schedule_conflict_once_per_pair(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    a = calendar_event(clock.now + timedelta(hours=5))
    b = calendar_event(clock.now + timedelta(hours=5, minutes=30), uid="b", summary="Звонок")
    feed.set(owner.organization_id, owner.user_id, calendar_response(a, b))
    assert await worker.run_cycle() == (1, 1)
    assert "Конфликт расписания" in transport.sent[0].text
    assert await worker.run_cycle() == (0, 0)

    feed.set(owner.organization_id, owner.user_id, calendar_response(a, b, a))  # duplicate rows
    assert await worker.run_cycle() == (0, 0)
    (conflict,) = await rows(session_factory, "SCHEDULE_CONFLICT")
    assert conflict.payload["event_ids"] == sorted([a["event_id"], b["event_id"]])

    await save_settings(session_factory, owner, meetings_enabled=False)
    c = calendar_event(clock.now + timedelta(hours=8), uid="c")
    d = calendar_event(clock.now + timedelta(hours=8), uid="d")
    feed.set(owner.organization_id, owner.user_id, calendar_response(c, d))
    assert await worker.run_cycle() == (0, 0)


async def test_deadline_once_and_respects_setting(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    event = calendar_event(clock.now + timedelta(hours=20), uid="dl", summary="Срок договора")
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(event, deadline_event_ids=(event["event_id"],)),
    )
    await save_settings(session_factory, owner, deadlines_enabled=False)
    assert await worker.run_cycle() == (0, 0)
    await save_settings(session_factory, owner, content_mode="STANDARD")
    assert await worker.run_cycle() == (1, 1)
    assert "Приближается дедлайн" in transport.sent[0].text
    assert "Срок договора" in transport.sent[0].text
    clock.advance(hours=1)
    assert await worker.run_cycle() == (0, 0)


async def test_important_meeting_from_calendar_analysis(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    await add_analysis(
        session_factory,
        owner,
        score=90,
        title="Совет директоров",
        source_type="yandex_calendar",
        source_timestamp=clock.now - timedelta(hours=1),  # past meeting: not announced
    )
    _, analysis_id = await add_analysis(
        session_factory,
        owner,
        score=90,
        title="Совет директоров",
        source_type="yandex_calendar",
        source_timestamp=clock.now + timedelta(days=1),
    )
    assert await worker.run_cycle() == (1, 1)
    (row,) = await rows(session_factory, "IMPORTANT_MEETING")
    assert row.dedup_key.startswith("important_meeting:") and str(analysis_id) in row.dedup_key
    assert "Важная встреча" in transport.sent[0].text
    assert "Synthetic body" not in transport.sent[0].text
    assert not await rows(session_factory, "URGENT_EMAIL")


async def test_important_meeting_cancelled_when_rc4_reanalyses(session_factory) -> None:
    owner = await linked_owner(session_factory)
    await save_settings(
        session_factory, owner, quiet_hours_enabled=True, quiet_start="00:00", quiet_end="23:59"
    )
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    _, analysis_id = await add_analysis(
        session_factory,
        owner,
        score=85,
        source_type="yandex_calendar",
        source_timestamp=clock.now + timedelta(days=1),
    )
    await worker.run_cycle()
    # RC4 deletes the old AnalysisResult when the event content changes.
    async with session_factory() as session:
        await session.execute(delete(AnalysisResult).where(AnalysisResult.id == analysis_id))
        await session.commit()
    await worker.produce()
    (row,) = await rows(session_factory, "IMPORTANT_MEETING")
    assert (row.status, row.last_error) == ("CANCELLED", "source_changed")


async def test_digest_and_today_include_calendar(session_factory) -> None:
    owner = await linked_owner(session_factory)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    tz = zoneinfo.ZoneInfo("Europe/Moscow")
    local = clock.now.astimezone(tz)
    await save_settings(
        session_factory,
        owner,
        morning_digest_enabled=True,
        morning_digest_time=(local - timedelta(minutes=5)).strftime("%H:%M"),
        meetings_enabled=False,
        deadlines_enabled=False,
        content_mode="STANDARD",
    )
    end_of_day = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), tz)
    soon = min(clock.now + timedelta(minutes=30), end_of_day.astimezone(UTC) - timedelta(minutes=2))
    meeting = calendar_event(soon, minutes=1, summary="Планерка")
    deadline = calendar_event(clock.now + timedelta(hours=48), uid="dl", summary="Сдать бюджет")
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(meeting, deadline, deadline_event_ids=(deadline["event_id"],)),
    )
    assert await worker.run_cycle() == (1, 1)
    digest = transport.sent[0].text
    assert "Утренний дайджест" in digest and "Планерка" in digest
    assert "Ближайшие дедлайны" in digest and "Сдать бюджет" in digest
    assert "Конфиденциальная повестка" not in digest

    bot = BotService(session_factory, transport, TELEGRAM, calendar=feed, clock=clock)
    async with session_factory() as session:
        link = await TelegramLinkService(session).active_link_for_owner(
            owner.organization_id, owner.user_id
        )
    settings = await _settings(session_factory, owner)
    async with session_factory() as session:
        today = (await bot._today(session, link, settings)).text
    assert "Планерка" in today and "Сдать бюджет" in today


async def _settings(factory, owner):
    async with factory() as session:
        return await NotificationSettingsService(session).get(owner.organization_id, owner.user_id)


async def test_capabilities_reflect_calendar_availability(session_factory, rc5_migrated) -> None:
    owner = await create_owner(session_factory)
    feed = FixtureCalendarFeed()
    with client_for(rc5_migrated, owner, TELEGRAM) as client:
        client.app.state.calendar_feed = feed
        caps = client.get("/api/v1/notifications/capabilities").json()["categories"]
        by_category = {item["category"]: item for item in caps}
        assert by_category["MEETING"] == {
            "category": "MEETING",
            "available": False,
            "reason": "Яндекс Календарь не подключен.",
        }
        assert by_category["URGENT_EMAIL"]["available"] is True
        feed.set(owner.organization_id, owner.user_id, calendar_response())
        caps = client.get("/api/v1/notifications/capabilities").json()["categories"]
        assert all(item["available"] for item in caps)
        settings = client.get("/api/v1/notifications/settings").json()
        assert settings["meeting_lead_minutes"] == 15
        bad = client.put(
            "/api/v1/notifications/settings",
            json={
                **{k: v for k, v in settings.items() if k != "muted_until"},
                "meeting_lead_minutes": 2,
            },
        )
        assert bad.status_code == 422
