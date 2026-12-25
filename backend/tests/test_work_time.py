from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from copilot_api.notifications.categories import local_now
from copilot_api.notifications.settings_service import NotificationSettingsUpdate
from copilot_api.routers.planner import Search, slots
from copilot_api.services.work_time import boundary, next_opening


def test_timezones_and_dst():
    for month, hour in [(1, 10), (7, 11)]:
        utc = datetime(2026, month, 5, 9, tzinfo=UTC)
        assert local_now("Europe/Paris", utc).hour == hour
        assert local_now("Asia/Kathmandu", utc).minute == 45
    assert NotificationSettingsUpdate(timezone="America/New_York").timezone == "America/New_York"
    assert boundary(date(2026, 3, 29), 2, 30, ZoneInfo("Europe/Paris")) == datetime(
        2026, 3, 29, 1, tzinfo=UTC
    )


def test_workdays_and_minutes():
    now = datetime(2026, 1, 2, 18, tzinfo=UTC)
    day = date(2026, 1, 3)
    query = Search(
        title="Отчёт",
        first=day,
        last=day,
        duration=30,
        zone="Asia/Yekaterinburg",
        weekdays=[5],
        work_start=8,
        start_minute=30,
        work_end=9,
        end_minute=15,
    )
    free = slots(query, [], now)
    assert free == [datetime(2026, 1, 3, 3, minute, tzinfo=UTC) for minute in (30, 45)]
    assert not slots(query.model_copy(update={"weekdays": [0]}), [], now)
    with pytest.raises(HTTPException):
        slots(query.model_copy(update={"work_end": 8}), [], now)
    prefs = dict(timezone=query.zone, weekdays=[5], start=8, start_minute=30, end=9, end_minute=15)
    assert next_opening(prefs, now) == free[0]
    assert next_opening(prefs, free[0]) is None
    assert next_opening(prefs, datetime(2026, 1, 3, 4, 15, tzinfo=UTC)) == datetime(
        2026, 1, 10, 3, 30, tzinfo=UTC
    )
    assert next_opening({}, now) is None
