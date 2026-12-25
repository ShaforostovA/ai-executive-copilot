"""Shared civil-time rules. Monday is 0, Sunday is 6."""

from datetime import UTC, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo, available_timezones

from pydantic import Field

ZONES = frozenset(available_timezones() - {"localtime", "Factory"})
Weekdays = Annotated[
    list[Annotated[int, Field(strict=True, ge=0, le=6)]], Field(min_length=1, max_length=7)
]


def boundary(day, hour, minute, zone):
    # A clock change can skip the requested minute. Advance to the first real minute.
    wall = datetime.combine(day, time(hour, minute))
    for _ in range(1441):
        instant = wall.replace(tzinfo=zone).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == wall:
            return instant
        wall += timedelta(minutes=1)
    raise ValueError("Invalid local date")


def next_opening(prefs, now):
    if not prefs.get("weekdays"):
        return None
    zone = ZoneInfo(prefs["timezone"])
    today = now.astimezone(zone).date()
    for delta in range(8):
        day = today + timedelta(days=delta)
        if day.weekday() not in prefs["weekdays"]:
            continue
        start = boundary(day, prefs["start"], prefs.get("start_minute", 0), zone)
        end = boundary(day, prefs["end"], prefs.get("end_minute", 0), zone)
        if start < end and now < end:
            return start if now < start else None
    raise ValueError("No available workday")
