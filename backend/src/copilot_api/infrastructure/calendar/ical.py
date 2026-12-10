from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from icalendar import Calendar

from copilot_api.infrastructure.calendar.models import (
    CalendarEvent,
    CalendarInfo,
    CalendarResponseError,
)

_MAX_EVENTS = 5000


def parse_calendar_events(
    calendar_data: str,
    calendar: CalendarInfo,
    resource_href: str,
    etag: str | None,
    range_start: datetime,
    range_end: datetime,
    default_timezone: str,
) -> list[CalendarEvent]:
    try:
        parsed = Calendar.from_ical(calendar_data)
        components = [
            _read_event(component, calendar, resource_href, etag, default_timezone)
            for component in parsed.walk("VEVENT")
        ]
        events = _expand_events(components, range_start, range_end)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        raise CalendarResponseError("Calendar server returned invalid iCalendar data.") from exc
    if len(events) > _MAX_EVENTS:
        raise CalendarResponseError("Calendar server returned too many event instances.")
    return events


def _read_event(
    component: object,
    calendar: CalendarInfo,
    resource_href: str,
    etag: str | None,
    default_timezone: str,
) -> CalendarEvent:
    uid = component.get("UID")
    start_property = component.get("DTSTART")
    if uid is None or start_property is None:
        raise ValueError("VEVENT requires UID and DTSTART")
    start_at, time_zone, all_day = _temporal(start_property, default_timezone)
    end_property = component.get("DTEND")
    if end_property is not None:
        end_at, _, _ = _temporal(end_property, default_timezone)
    else:
        duration_property = component.get("DURATION")
        if duration_property is not None:
            end_at = start_at + duration_property.dt
        else:
            end_at = start_at + (timedelta(days=1) if all_day else timedelta())
    if end_at < start_at:
        raise ValueError("VEVENT ends before it starts")
    recurrence_property = component.get("RECURRENCE-ID")
    recurrence_id = (
        _temporal(recurrence_property, default_timezone)[0].isoformat()
        if recurrence_property is not None
        else None
    )
    last_modified_property = component.get("LAST-MODIFIED")
    last_modified = (
        _temporal(last_modified_property, default_timezone)[0]
        if last_modified_property is not None
        else None
    )
    recurrence_property = component.get("RRULE")
    return CalendarEvent(
        uid=str(uid),
        calendar_id=calendar.calendar_id,
        resource_href=resource_href,
        etag=etag,
        recurrence_id=recurrence_id,
        summary=str(component.get("SUMMARY", "Без названия")),
        description=_optional_text(component.get("DESCRIPTION")),
        location=_optional_text(component.get("LOCATION")),
        start_at=start_at,
        end_at=end_at,
        time_zone=time_zone,
        all_day=all_day,
        status=str(component.get("STATUS", "CONFIRMED")).upper(),
        recurrence_rule=(
            recurrence_property.to_ical().decode("ascii")
            if recurrence_property is not None
            else None
        ),
        excluded_instances=_excluded_instances(component, default_timezone),
        sequence=int(component.get("SEQUENCE", 0)),
        last_modified=last_modified,
    )


def _temporal(property_value: object, default_timezone: str) -> tuple[datetime, str, bool]:
    raw = property_value.dt
    if isinstance(raw, datetime):
        timezone_name = property_value.params.get("TZID")
        if raw.tzinfo is None:
            zone = ZoneInfo(timezone_name or default_timezone)
            raw = raw.replace(tzinfo=zone)
            effective_name = timezone_name or default_timezone
        else:
            effective_name = timezone_name or str(raw.tzinfo)
        return raw.astimezone(UTC), effective_name, False
    if isinstance(raw, date):
        return datetime.combine(raw, time.min, tzinfo=UTC), "UTC", True
    raise ValueError("Unsupported calendar temporal value")


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def _expand_events(
    components: list[CalendarEvent],
    range_start: datetime,
    range_end: datetime,
) -> list[CalendarEvent]:
    masters = {event.uid: event for event in components if event.recurrence_rule}
    exceptions: dict[tuple[str, str], CalendarEvent] = {}
    excluded: dict[str, set[str]] = {}
    plain_events: list[CalendarEvent] = []
    expanded: list[CalendarEvent] = []
    for event in components:
        if event.recurrence_id:
            exceptions[(event.uid, event.recurrence_id)] = event
        if not event.recurrence_rule:
            plain_events.append(event)
        if event.recurrence_rule:
            excluded[event.uid] = set(event.excluded_instances)

    for event in plain_events:
        if event.recurrence_id and event.uid in masters:
            continue
        expanded.append(event)

    for master in masters.values():
        duration = master.end_at - master.start_at
        rule = rrulestr(master.recurrence_rule, dtstart=master.start_at)
        count = 0
        for occurrence in rule:
            if occurrence > range_end:
                break
            if occurrence + duration < range_start:
                continue
            key = occurrence.isoformat()
            if key in excluded[master.uid]:
                continue
            exception = exceptions.pop((master.uid, key), None)
            if exception is not None:
                expanded.append(exception)
            else:
                expanded.append(
                    master.model_copy(
                        update={
                            "start_at": occurrence,
                            "end_at": occurrence + duration,
                            "recurrence_id": key,
                        }
                    )
                )
            count += 1
            if count > _MAX_EVENTS:
                raise CalendarResponseError("Calendar recurrence expansion limit exceeded.")

    expanded.extend(exceptions.values())
    unique: dict[tuple[str, str], CalendarEvent] = {}
    for event in expanded:
        if not _overlaps(event, range_start, range_end):
            continue
        key = (event.uid, event.recurrence_id or "master")
        current = unique.get(key)
        if current is None or event.sequence >= current.sequence:
            unique[key] = event
    return list(unique.values())


def _excluded_instances(component: object, default_timezone: str) -> set[str]:
    excluded: set[str] = set()
    values = component.get("EXDATE")
    if values is None:
        return excluded
    if not isinstance(values, list):
        values = [values]
    for value in values:
        for item in value.dts:
            temporal = SimpleNamespace(dt=item.dt, params=value.params)
            excluded.add(_temporal(temporal, default_timezone)[0].isoformat())
    return excluded


def _overlaps(event: CalendarEvent, range_start: datetime, range_end: datetime) -> bool:
    if event.start_at == event.end_at:
        return range_start <= event.start_at < range_end
    return event.start_at < range_end and event.end_at > range_start
