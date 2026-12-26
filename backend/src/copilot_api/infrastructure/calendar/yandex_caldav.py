import hashlib
import os
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from urllib.parse import quote, urljoin, urlsplit
from xml.sax.saxutils import escape

import httpx
from icalendar import Calendar, Event

from copilot_api.infrastructure.calendar.ical import parse_calendar_events
from copilot_api.infrastructure.calendar.models import (
    CalendarAuthenticationError,
    CalendarBatch,
    CalendarEvent,
    CalendarInfo,
    CalendarNetworkError,
    CalendarRateLimitError,
    CalendarResponseError,
    CalendarSyncTokenError,
)
from copilot_api.infrastructure.calendar.provider import CalendarProvider

_NAMESPACES = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
}
_MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class YandexCalDAVClient(CalendarProvider):
    def __init__(
        self,
        base_url: str = "https://caldav.yandex.ru",
        timeout_seconds: float = 20.0,
        default_timezone: str = "Europe/Moscow",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout_seconds = timeout_seconds
        self.default_timezone = default_timezone
        self._client = client or httpx.AsyncClient(
            verify=True,
            trust_env=False,
            proxy="http://yandex-gate:8443" if os.getenv("COPILOT_YANDEX_RELAY") == "1" else None,
            timeout=httpx.Timeout(timeout_seconds),
        )
        self._owns_client = client is None

    async def __aenter__(self) -> "YandexCalDAVClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def list_calendars(self, username: str, password: str) -> list[CalendarInfo]:
        principal = self.base_url + f"principals/users/{quote(username, safe='@')}/"
        body = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><c:calendar-home-set/></d:prop>
</d:propfind>"""
        response = await self._request("PROPFIND", principal, username, password, body, "0")
        home = _parse_xml(response.content).find(".//c:calendar-home-set/d:href", _NAMESPACES)
        if home is None or not home.text:
            raise CalendarResponseError("Calendar server did not return calendar-home-set.")
        home_url = _safe_url(self.base_url, urljoin(self.base_url, home.text))
        body = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop>
    <d:resourcetype/><d:displayname/><c:calendar-color/><d:sync-token/>
  </d:prop>
</d:propfind>"""
        response = await self._request("PROPFIND", home_url, username, password, body, "1")
        calendars: list[CalendarInfo] = []
        for item in _parse_xml(response.content).findall("d:response", _NAMESPACES):
            resource_type = item.find(".//d:resourcetype", _NAMESPACES)
            href = item.find("d:href", _NAMESPACES)
            if (
                resource_type is None
                or resource_type.find("c:calendar", _NAMESPACES) is None
                or href is None
                or not href.text
            ):
                continue
            calendar_href = _safe_url(self.base_url, urljoin(self.base_url, href.text))
            display_name = item.find(".//d:displayname", _NAMESPACES)
            color = item.find(".//c:calendar-color", _NAMESPACES)
            sync_token = item.find(".//d:sync-token", _NAMESPACES)
            calendars.append(
                CalendarInfo(
                    calendar_id=hashlib.sha256(calendar_href.encode()).hexdigest()[:32],
                    href=calendar_href,
                    name=(display_name.text or "Calendar")
                    if display_name is not None
                    else "Calendar",
                    color=color.text if color is not None else None,
                    sync_token=(sync_token.text or None) if sync_token is not None else None,
                )
            )
        return calendars

    async def fetch_events(
        self,
        username: str,
        password: str,
        calendars: list[CalendarInfo],
        start: datetime,
        end: datetime,
    ) -> CalendarBatch:
        events: list[CalendarEvent] = []
        deleted_hrefs: list[str] = []
        sync_tokens: dict[str, str | None] = {}
        full_sync_calendar_ids: set[str] = set()
        for calendar in calendars:
            try:
                if calendar.sync_token is None:
                    raise CalendarSyncTokenError
                batch = await self._sync_collection(calendar, username, password, start, end)
            except CalendarSyncTokenError:
                batch = await self._calendar_query(calendar, username, password, start, end)
            events.extend(batch.events)
            deleted_hrefs.extend(batch.deleted_hrefs)
            sync_tokens.update(batch.sync_tokens)
            full_sync_calendar_ids.update(batch.full_sync_calendar_ids)
        return CalendarBatch(
            events=events,
            deleted_hrefs=deleted_hrefs,
            sync_tokens=sync_tokens,
            full_sync_calendar_ids=full_sync_calendar_ids,
        )

    async def _calendar_query(
        self,
        calendar: CalendarInfo,
        username: str,
        password: str,
        start: datetime,
        end: datetime,
    ) -> CalendarBatch:
        body = f"""<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/><c:calendar-data/></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
    <c:time-range start="{_ical_time(start)}" end="{_ical_time(end)}"/>
  </c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>"""
        response = await self._request("REPORT", calendar.href, username, password, body, "1")
        return self._parse_batch(
            response,
            calendar,
            start,
            end,
            full_sync=True,
        )

    async def _sync_collection(
        self,
        calendar: CalendarInfo,
        username: str,
        password: str,
        start: datetime,
        end: datetime,
    ) -> CalendarBatch:
        body = f"""<?xml version="1.0" encoding="utf-8"?>
<d:sync-collection xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:sync-token>{escape(calendar.sync_token or "")}</d:sync-token>
  <d:sync-level>infinite</d:sync-level>
  <d:prop><d:getetag/><c:calendar-data/></d:prop>
</d:sync-collection>"""
        response = await self._request(
            "REPORT",
            calendar.href,
            username,
            password,
            body,
            None,
            allow_sync_errors=True,
        )
        return self._parse_batch(response, calendar, start, end, full_sync=False)

    def _parse_batch(
        self,
        response: httpx.Response,
        calendar: CalendarInfo,
        start: datetime,
        end: datetime,
        full_sync: bool,
    ) -> CalendarBatch:
        root = _parse_xml(response.content)
        events: list[CalendarEvent] = []
        deleted_hrefs: list[str] = []
        for item in root.findall("d:response", _NAMESPACES):
            href_element = item.find("d:href", _NAMESPACES)
            if href_element is None or not href_element.text:
                continue
            href = urljoin(self.base_url, href_element.text)
            data = item.find(".//c:calendar-data", _NAMESPACES)
            if data is None:
                status = item.find(".//d:status", _NAMESPACES)
                if status is not None and "404" in (status.text or ""):
                    deleted_hrefs.append(href)
                continue
            etag = item.find(".//d:getetag", _NAMESPACES)
            calendar_data = "".join(data.itertext())
            events.extend(
                parse_calendar_events(
                    calendar_data,
                    calendar,
                    href,
                    etag.text if etag is not None else None,
                    start,
                    end,
                    self.default_timezone,
                )
            )
        token = root.find("d:sync-token", _NAMESPACES)
        sync_token = token.text if token is not None and token.text else calendar.sync_token
        return CalendarBatch(
            events=events,
            deleted_hrefs=deleted_hrefs,
            sync_tokens={calendar.calendar_id: sync_token},
            full_sync_calendar_ids={calendar.calendar_id} if full_sync else set(),
        )

    async def create_once(self, username, password, target, uid, title, start, end, verify):
        """One conditional PUT only. Reconcile timeouts and replays by reading the same UID."""
        href = _safe_url(self.base_url, target.href)
        resource = _safe_url(self.base_url, href.rstrip("/") + "/" + quote(uid, safe="") + ".ics")
        auth = (username, password)

        async def read():
            response = await self._client.get(
                resource, auth=auth, timeout=self.timeout_seconds, follow_redirects=False
            )
            if response.status_code == 404:
                return False
            if response.status_code != 200 or len(response.content) > _MAX_RESPONSE_BYTES:
                raise CalendarResponseError("Cannot verify resource.")
            events = parse_calendar_events(
                response.text, target, resource, None, start, end, self.default_timezone
            )
            if (
                len(events) != 1
                or (events[0].uid, events[0].summary, events[0].start_at, events[0].end_at)
                != (uid, title, start, end)
                or events[0].status == "CANCELLED"
            ):
                raise CalendarResponseError("Calendar UID does not match the confirmed event.")
            return True

        try:
            if await read():
                return
            permissions = await self._request(
                "PROPFIND",
                href,
                username,
                password,
                '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-privilege-set/></d:prop></d:propfind>',
                "0",
            )
            root = _parse_xml(permissions.content)
            if not any(
                root.find(".//d:current-user-privilege-set/d:privilege/d:" + key, _NAMESPACES)
                is not None
                for key in ("bind", "write", "all")
            ):
                raise CalendarAuthenticationError("Calendar does not grant create permission.")
            await verify()
            calendar = Calendar()
            calendar.add("prodid", "-//AI Executive Co-pilot//EN")
            calendar.add("version", "2.0")
            event = Event()
            event.add("uid", uid)
            event.add("dtstamp", datetime.now(UTC))
            event.add("dtstart", start)
            event.add("dtend", end)
            event.add("summary", title)
            calendar.add_component(event)
            try:
                response = await self._client.put(
                    resource,
                    auth=auth,
                    headers={"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
                    content=calendar.to_ical(),
                    timeout=self.timeout_seconds,
                    follow_redirects=False,
                )
                if response.status_code not in (200, 201, 204, 412):
                    raise CalendarResponseError("Calendar did not acknowledge creation.")
            except httpx.RequestError:
                # The server may have committed the PUT. Never retry a write here.
                pass
            if not await read():
                raise CalendarResponseError("Calendar creation not confirmed.")
        except httpx.RequestError as exc:
            raise CalendarNetworkError("Cannot confirm remote event.") from exc

    async def _request(
        self,
        method: str,
        url: str,
        username: str,
        password: str,
        body: str,
        depth: str | None,
        allow_sync_errors: bool = False,
    ) -> httpx.Response:
        headers = {"Content-Type": "application/xml; charset=utf-8"}
        if depth is not None:
            headers["Depth"] = depth
        try:
            response = await self._client.request(
                method,
                url,
                auth=(username, password),
                headers=headers,
                content=body.encode("utf-8"),
                timeout=self.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise CalendarNetworkError("Calendar request timed out.") from exc
        except httpx.RequestError as exc:
            raise CalendarNetworkError("Calendar network request failed.") from exc
        if len(response.content) > _MAX_RESPONSE_BYTES:
            raise CalendarResponseError("Calendar response is too large.")
        if allow_sync_errors and response.status_code in {404, 410, 501}:
            raise CalendarSyncTokenError("Calendar sync token is not accepted.")
        if response.status_code in {401, 403}:
            raise CalendarAuthenticationError("Calendar authentication failed.")
        if response.status_code == 429:
            raise CalendarRateLimitError("Calendar rate limit exceeded.")
        if response.status_code >= 400:
            raise CalendarResponseError(
                f"Calendar request failed with HTTP status {response.status_code}."
            )
        return response


def _parse_xml(content: bytes) -> ET.Element:
    upper = content.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise CalendarResponseError("Calendar server returned unsafe XML.")
    try:
        return ET.fromstring(content)
    except ET.ParseError as exc:
        raise CalendarResponseError("Calendar server returned invalid XML.") from exc


def _safe_url(base_url: str, value: str) -> str:
    base = urlsplit(base_url)
    candidate = urlsplit(value)
    if candidate.scheme != "https" or candidate.netloc != base.netloc:
        raise CalendarResponseError("Calendar server returned an unsafe resource URL.")
    return value


def _ical_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
