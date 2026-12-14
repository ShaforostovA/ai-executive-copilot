"""Meeting time zones: an IANA name ("Asia/Yekaterinburg") or the fixed offset the client
sent with `meeting_at` ("+05:00"). Nothing is guessed: no zone → no calendar date."""

import re
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_OFFSET = re.compile(r"^[+-](0\d|1[0-4]):[0-5]\d$")


def to_zone(value: str) -> tzinfo | None:
    if _OFFSET.match(value):
        sign = 1 if value[0] == "+" else -1
        hours, minutes = int(value[1:3]), int(value[4:6])
        return timezone(sign * timedelta(hours=hours, minutes=minutes))
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def zone_label(meeting_at: datetime | None, explicit: str | None) -> str | None:
    """The explicit IANA zone if valid, else the offset carried by `meeting_at` itself."""
    if explicit:
        return explicit if to_zone(explicit) is not None else None
    if meeting_at is None or meeting_at.utcoffset() is None:
        return None
    offset = meeting_at.utcoffset()
    assert offset is not None
    total = int(offset.total_seconds() // 60)
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 60:02d}:{total % 60:02d}"
