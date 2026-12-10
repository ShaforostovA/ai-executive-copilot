from datetime import UTC, datetime
from html import escape

import httpx
import pytest

from copilot_api.infrastructure.calendar.mock import MockCalendarProvider
from copilot_api.infrastructure.calendar.models import (
    CalendarAuthenticationError,
    CalendarInfo,
    CalendarNetworkError,
    CalendarResponseError,
)
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient

_RANGE_START = datetime(2026, 12, 14, tzinfo=UTC)
_RANGE_END = datetime(2026, 12, 20, tzinfo=UTC)
_WORK_HREF = "https://caldav.yandex.ru/calendars/user/work/"


def _calendar(sync_token: str | None = None) -> CalendarInfo:
    return CalendarInfo(
        calendar_id="work-id",
        href=_WORK_HREF,
        name="Work",
        sync_token=sync_token,
    )


def _xml(items: str, sync_token: str | None = None) -> str:
    token = f"<d:sync-token>{sync_token}</d:sync-token>" if sync_token else ""
    return (
        '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        f"{items}{token}</d:multistatus>"
    )


def _event_response(ics: str, href: str = "/calendars/user/work/meeting.ics") -> str:
    return f"""<d:response><d:href>{href}</d:href><d:propstat><d:prop>
<d:getetag>\"etag-1\"</d:getetag><c:calendar-data>{escape(ics)}</c:calendar-data>
</d:prop></d:propstat></d:response>"""


def _event(uid: str, start: str, end: str, extra: str = "", summary: str = "Meeting") -> str:
    return f"""BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:{uid}\r
DTSTART:{start}\r
DTEND:{end}\r
SUMMARY:{summary}\r
{extra}\r
END:VEVENT\r
END:VCALENDAR\r
"""


@pytest.mark.asyncio
async def test_discovery_and_verify_are_read_only() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/principals/users/user@yandex.ru/":
            body = _xml(
                """<d:response><d:href>/principals/users/user@yandex.ru/</d:href>
<d:propstat><d:prop><c:calendar-home-set><d:href>/calendars/user/</d:href>
</c:calendar-home-set></d:prop></d:propstat></d:response>"""
            )
        else:
            body = _xml(
                """<d:response><d:href>/calendars/user/</d:href><d:propstat><d:prop>
<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
<d:response><d:href>/calendars/user/work/</d:href><d:propstat><d:prop>
<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>
<d:displayname>Рабочий</d:displayname><c:calendar-color>#00AAFF</c:calendar-color>
<d:sync-token>token-1</d:sync-token>
</d:prop></d:propstat></d:response>"""
            )
        return httpx.Response(207, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = YandexCalDAVClient(client=client)
        await provider.verify_credentials("user@yandex.ru", "synthetic-app-password")

    assert [request.method for request in requests] == ["PROPFIND", "PROPFIND"]
    assert requests[0].headers["authorization"].startswith("Basic ")
    assert requests[0].headers["depth"] == "0"
    assert requests[1].headers["depth"] == "1"


@pytest.mark.asyncio
async def test_calendar_query_parses_timezone_recurrence_exceptions_and_all_day() -> None:
    recurring = """BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:weekly\r
DTSTART:20261214T090000Z\r
DTEND:20261214T100000Z\r
RRULE:FREQ=DAILY;COUNT=3\r
EXDATE:20261215T090000Z\r
SUMMARY:Recurring\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:weekly\r
RECURRENCE-ID:20261216T090000Z\r
DTSTART:20261216T103000Z\r
DTEND:20261216T113000Z\r
SUMMARY:Moved occurrence\r
END:VEVENT\r
END:VCALENDAR\r
"""
    timed = _event(
        "moscow",
        "20261215T100000",
        "20261215T110000",
        summary="Moscow meeting",
    ).replace("DTSTART:20261215T100000", "DTSTART;TZID=Europe/Moscow:20261215T100000")
    all_day = _event("all-day", "20261217", "20261218").replace(
        "DTSTART:20261217", "DTSTART;VALUE=DATE:20261217"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "REPORT"
        assert b"20261214T000000Z" in request.content
        body = _event_response(recurring) + _event_response(timed) + _event_response(all_day)
        return httpx.Response(207, text=_xml(body, "token-2"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = YandexCalDAVClient(client=client)
        batch = await provider.fetch_events(
            "user@yandex.ru",
            "synthetic-app-password",
            [_calendar()],
            _RANGE_START,
            _RANGE_END,
        )

    by_id = {event.uid: event for event in batch.events}
    assert by_id["moscow"].start_at == datetime(2026, 12, 15, 7, 0, tzinfo=UTC)
    assert by_id["moscow"].time_zone == "Europe/Moscow"
    assert by_id["all-day"].all_day is True
    assert by_id["all-day"].end_at == datetime(2026, 12, 18, tzinfo=UTC)
    recurring_events = [event for event in batch.events if event.uid == "weekly"]
    assert len(recurring_events) == 2
    assert {event.recurrence_id for event in recurring_events} == {
        "2026-12-14T09:00:00+00:00",
        "2026-12-16T09:00:00+00:00",
    }
    moved = next(event for event in recurring_events if event.summary == "Moved occurrence")
    assert moved.start_at == datetime(2026, 12, 16, 10, 30, tzinfo=UTC)
    assert batch.sync_tokens == {"work-id": "token-2"}
    assert batch.full_sync_calendar_ids == {"work-id"}


@pytest.mark.asyncio
async def test_sync_collection_reports_changes_and_deleted_href() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert b"<d:sync-token>token-1</d:sync-token>" in request.content
        changed = _event("changed", "20261215T120000Z", "20261215T130000Z", summary="Updated")
        deleted = """<d:response><d:href>/calendars/user/work/deleted.ics</d:href>
<d:status>HTTP/1.1 404 Not Found</d:status></d:response>"""
        return httpx.Response(207, text=_xml(_event_response(changed) + deleted, "token-2"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = YandexCalDAVClient(client=client)
        batch = await provider.fetch_events(
            "user@yandex.ru",
            "synthetic-app-password",
            [_calendar("token-1")],
            _RANGE_START,
            _RANGE_END,
        )

    assert batch.events[0].summary == "Updated"
    assert batch.deleted_hrefs == ["https://caldav.yandex.ru/calendars/user/work/deleted.ics"]
    assert batch.sync_tokens == {"work-id": "token-2"}
    assert batch.full_sync_calendar_ids == set()


@pytest.mark.asyncio
async def test_rejected_sync_token_falls_back_to_full_query() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(404)
        assert b"c:calendar-query" in request.content
        return httpx.Response(207, text=_xml("", "fresh-token"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = YandexCalDAVClient(client=client)
        batch = await provider.fetch_events(
            "user@yandex.ru",
            "synthetic-app-password",
            [_calendar("stale-token")],
            _RANGE_START,
            _RANGE_END,
        )

    assert calls == 2
    assert batch.full_sync_calendar_ids == {"work-id"}
    assert batch.sync_tokens == {"work-id": "fresh-token"}


@pytest.mark.asyncio
async def test_authentication_network_and_unsafe_xml_errors_are_safe() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(401, text="private-body"))
    ) as client:
        provider = YandexCalDAVClient(client=client)
        with pytest.raises(CalendarAuthenticationError) as error:
            await provider.list_calendars("user@yandex.ru", "synthetic-app-password")
        assert "private-body" not in str(error.value)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as client:
        provider = YandexCalDAVClient(client=client)
        with pytest.raises(CalendarNetworkError):
            await provider.list_calendars("user@yandex.ru", "synthetic-app-password")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(207, text="<!DOCTYPE unsafe><d:multistatus/>")
        )
    ) as client:
        provider = YandexCalDAVClient(client=client)
        with pytest.raises(CalendarResponseError):
            await provider.list_calendars("user@yandex.ru", "synthetic-app-password")


@pytest.mark.asyncio
async def test_mock_calendar_provider_contract() -> None:
    provider = MockCalendarProvider()
    calendars = await provider.list_calendars("synthetic", "synthetic")
    batch = await provider.fetch_events(
        "synthetic",
        "synthetic",
        calendars,
        datetime.now(UTC),
        datetime.now(UTC).replace(year=datetime.now(UTC).year + 1),
    )

    assert len(calendars) == 2
    assert batch.events
    assert provider.list_calls == 1
    assert provider.fetch_calls == 1
