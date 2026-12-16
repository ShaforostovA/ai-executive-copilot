"""RC5 calendar feed (RC4 contract shape) and calendar notification rendering — no database."""

import importlib.util
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from rc5_calendar_fixtures import calendar_event, calendar_response

from copilot_api.notifications.calendar_feed import (
    CALENDAR_NOT_CONNECTED,
    CALENDAR_NOT_MERGED,
    FixtureCalendarFeed,
    RC4CalendarFeed,
    UnavailableCalendarFeed,
    parse_contract_payload,
)
from copilot_api.notifications.categories import ContentMode, NotificationCategory
from copilot_api.notifications.rendering import (
    RenderContext,
    render_conflict,
    render_deadline,
    render_outdated_calendar_notice,
    render_upcoming_meeting,
)
from copilot_api.notifications.settings_service import NotificationSettings, category_allowed

NOW = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)


def context(mode: ContentMode) -> RenderContext:
    return RenderContext(mode, "Asia/Yekaterinburg", "https://copilot.example.test")


def test_contract_payload_is_parsed_without_description() -> None:
    event = calendar_event(NOW + timedelta(minutes=10), score=82)
    snapshot = parse_contract_payload(calendar_response(event))
    item = snapshot.occurrences[0]
    assert snapshot.available and item.summary == "Совет директоров" and item.score == 82
    assert not hasattr(item, "description")
    assert item.start_at == NOW + timedelta(minutes=10)


def test_naive_timestamps_are_rejected() -> None:
    event = calendar_event(NOW)
    event["start_at"] = "2026-12-10T06:00:00"
    with pytest.raises(ValueError):
        parse_contract_payload(calendar_response(event))


def test_recurring_occurrences_have_distinct_identity_and_versions() -> None:
    first = calendar_event(NOW, uid="weekly@yandex.ru")
    second = calendar_event(NOW + timedelta(days=7), uid="weekly@yandex.ru")
    items = parse_contract_payload(calendar_response(first, second)).occurrences
    assert items[0].identity != items[1].identity
    moved = dict(first, start_at=(NOW + timedelta(hours=1)).isoformat())
    moved["end_at"] = (NOW + timedelta(hours=2)).isoformat()
    (rescheduled,) = parse_contract_payload(calendar_response(moved)).occurrences
    assert rescheduled.identity == items[0].identity
    assert rescheduled.version != items[0].version
    assert len(items[0].identity) < 80  # bounded dedup keys even for long occurrence IDs


def test_conflict_pairs_are_reported_once_in_canonical_order() -> None:
    a = calendar_event(NOW)
    b = calendar_event(NOW + timedelta(minutes=30), uid="b")
    c = calendar_event(NOW + timedelta(minutes=45), uid="c")
    cancelled = calendar_event(NOW, uid="d", status="CANCELLED")
    snapshot = parse_contract_payload(calendar_response(a, b, c, cancelled))
    pairs = snapshot.conflict_pairs()
    assert len(pairs) == 3
    assert all(str(first.event_id) < str(second.event_id) for first, second in pairs)
    assert len(snapshot.active()) == 3


@pytest.mark.asyncio
async def test_fixture_feed_window_and_unconnected_owner() -> None:
    org, owner = uuid4(), uuid4()
    inside = calendar_event(NOW + timedelta(hours=1))
    outside = calendar_event(NOW + timedelta(days=5), uid="later")
    feed = FixtureCalendarFeed()
    feed.set(
        org, owner, calendar_response(inside, outside, deadline_event_ids=(outside["event_id"],))
    )
    snapshot = await feed.snapshot(None, org, owner, NOW, NOW + timedelta(hours=72))
    assert [str(item.event_id) for item in snapshot.occurrences] == [inside["event_id"]]
    assert snapshot.deadline_event_ids == frozenset()
    missing = await feed.snapshot(None, uuid4(), owner, NOW, NOW + timedelta(hours=1))
    assert not missing.available and missing.reason == CALENDAR_NOT_CONNECTED


@pytest.mark.asyncio
async def test_unavailable_feed_is_honest() -> None:
    snapshot = await UnavailableCalendarFeed().snapshot(None, uuid4(), uuid4(), NOW, NOW)
    assert not snapshot.available and snapshot.reason == CALENDAR_NOT_MERGED
    assert snapshot.occurrences == () and snapshot.conflict_pairs() == []


@pytest.mark.skipif(
    importlib.util.find_spec("copilot_api.services.calendar") is not None,
    reason="RC4 calendar service is present (trial merge); covered by the PostgreSQL adapter test.",
)
def test_rc4_feed_reports_missing_rc4() -> None:
    assert RC4CalendarFeed().integrated is False


def test_meeting_reminder_privacy_by_content_mode() -> None:
    event = calendar_event(NOW + timedelta(minutes=15), score=85)
    item = parse_contract_payload(calendar_response(event)).occurrences[0]
    minimal = render_upcoming_meeting(item, context(ContentMode.MINIMAL), NOW)
    assert "Встреча через 15 мин" in minimal and "11:15–12:15" in minimal
    assert "Совет" not in minimal and "Утверждение" not in minimal
    standard = render_upcoming_meeting(item, context(ContentMode.STANDARD), NOW)
    assert "Совет директоров" in standard and "Утверждение бюджета" in standard
    assert "Переговорная" not in standard
    extended = render_upcoming_meeting(item, context(ContentMode.EXTENDED), NOW, rescheduled=True)
    assert "Переговорная 5" in extended and "(время изменено)" in extended
    for text in (minimal, standard, extended):
        assert "Конфиденциальная повестка" not in text
        assert f"/sources/{item.source_id}" in text
        assert "calendar_id" not in text and "@yandex.ru" not in text


def test_conflict_deadline_and_outdated_messages() -> None:
    a = calendar_event(NOW, summary="Совещание <A&B>")
    b = calendar_event(NOW + timedelta(minutes=30), uid="b", summary="Звонок")
    snapshot = parse_contract_payload(calendar_response(a, b))
    first, second = snapshot.conflict_pairs()[0]
    text = render_conflict(first, second, context(ContentMode.STANDARD))
    assert "Конфликт расписания" in text and "Совещание &lt;A&amp;B&gt;" in text
    assert "Совещание" not in render_conflict(first, second, context(ContentMode.MINIMAL))
    deadline = render_deadline(first, context(ContentMode.MINIMAL), rescheduled=True)
    assert "Приближается дедлайн" in deadline and "(срок изменен)" in deadline
    assert "отменено" in render_outdated_calendar_notice(True, context(ContentMode.MINIMAL))
    assert "изменилось" in render_outdated_calendar_notice(False, context(ContentMode.MINIMAL))


def test_calendar_categories_follow_settings() -> None:
    settings = NotificationSettings(meetings_enabled=False, min_score=70)
    assert not category_allowed(settings, NotificationCategory.MEETING, None)
    assert not category_allowed(settings, NotificationCategory.SCHEDULE_CONFLICT, None)
    assert not category_allowed(settings, NotificationCategory.IMPORTANT_MEETING, 90)
    assert category_allowed(settings, NotificationCategory.DEADLINE, None)
    enabled = NotificationSettings(min_score=70)
    assert category_allowed(enabled, NotificationCategory.IMPORTANT_MEETING, 75)
    assert not category_allowed(enabled, NotificationCategory.IMPORTANT_MEETING, 60)


def test_all_day_events_are_not_schedule_conflicts() -> None:
    start = datetime(2026, 12, 11, 5, 0, tzinfo=UTC)
    vacation = calendar_event(start - timedelta(hours=5), minutes=24 * 60, all_day=True, uid="v")
    meeting = calendar_event(start, uid="m")
    payload = calendar_response(vacation, meeting)
    # RC4 reports all-day overlaps as conflicts; emulate that explicitly.
    payload["events"][0]["conflict_event_ids"] = [meeting["event_id"]]
    payload["events"][1]["conflict_event_ids"] = [vacation["event_id"]]
    snapshot = parse_contract_payload(payload)
    assert snapshot.conflict_pairs() == []
