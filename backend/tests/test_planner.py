from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from copilot_api.infrastructure.calendar.models import CalendarAuthenticationError, CalendarInfo
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
from copilot_api.routers.planner import Confirmation, Search, slots


def test_local_working_hours_timezone_and_buffer():
    start = datetime(2026, 12, 17, 6, tzinfo=UTC)
    query = Search(
        title="Тема", duration=30, first=start.date(), last=start.date(), zone="Europe/Moscow"
    )
    event = SimpleNamespace(
        start_at=start, end_at=start + timedelta(minutes=30), status="CONFIRMED"
    )
    options = slots(query, [event], start - timedelta(hours=2))
    assert options[0] == start + timedelta(minutes=45)
    assert slots(query, [event], start, start + timedelta(minutes=30)) == []
    assert slots(query, [event], start, start + timedelta(minutes=40))
    assert not slots(query, [], start, start + timedelta(hours=9))
    with pytest.raises(ValueError):
        Confirmation(confirmed=False, version="x")
    with pytest.raises(ValueError):
        Confirmation(confirmed=True, version="x", title="changed")


@pytest.mark.asyncio
async def test_conditional_create_timeout_after_commit_and_replay():
    stored = None
    checks = []
    writes = []
    allow = False

    def handler(request):
        nonlocal stored
        if request.method == "PROPFIND":
            key = "bind" if allow else "read"
            return httpx.Response(
                207,
                text=f'<multistatus xmlns="DAV:"><current-user-privilege-set><privilege><{key}/></privilege></current-user-privilege-set></multistatus>',
            )
        if request.method == "GET":
            return httpx.Response(200, content=stored) if stored else httpx.Response(404)
        assert request.method == "PUT" and request.headers["If-None-Match"] == "*"
        assert checks == [True]
        writes.append(request.url)
        stored = request.content
        assert b"ATTENDEE" not in stored
        raise httpx.ReadTimeout("timeout")

    async def verify():
        checks.append(True)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        cal = YandexCalDAVClient(client=client)
        target = CalendarInfo(calendar_id="1", name="work", href="https://caldav.yandex.ru/work/")
        start = datetime(2026, 12, 17, 8, tzinfo=UTC)
        args = (
            "user",
            "test",
            target,
            "synthetic-uid",
            "Совещание",
            start,
            start + timedelta(hours=1),
            verify,
        )
        with pytest.raises(CalendarAuthenticationError):
            await cal.create_once(*args)
        assert not writes
        allow = True
        await cal.create_once(*args)
        await cal.create_once(*args)
        assert len(writes) == 1 and len(checks) == 1
