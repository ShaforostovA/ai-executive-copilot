from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from copilot_api.infrastructure.calendar.models import (
    CalendarAuthenticationError,
    CalendarRateLimitError,
)
from copilot_api.routers import calendar
from copilot_api.schemas.calendar import (
    CalendarEventsResponse,
    CalendarSyncResponse,
)
from copilot_api.schemas.common import DataOrigin, IntegrationState
from copilot_api.schemas.dashboard import IntegrationStatus

_CONNECTION_ID = UUID("77777777-7777-4777-8777-777777777777")


def _integration() -> IntegrationStatus:
    return IntegrationStatus(
        integration_id=_CONNECTION_ID,
        provider="yandex_calendar",
        status=IntegrationState.CONNECTED,
        last_sync_at=None,
        detail="Synthetic calendar",
        data_origin=DataOrigin.DEMO,
        credentials_configured=True,
    )


class CalendarServiceStub:
    async def connect(self, principal, email, password):
        return _integration()

    async def verify(self, principal):
        return _integration()

    async def list_calendars(self, principal):
        return []

    async def select_calendars(self, principal, calendar_ids):
        return []

    async def sync(self, principal, workflow=None):
        return CalendarSyncResponse(
            connection_id=_CONNECTION_ID,
            imported_events=0,
            updated_events=0,
            deleted_events=0,
            analyzed_events=0,
            range_start=datetime.now(UTC),
            range_end=datetime.now(UTC),
        )

    async def revoke(self, principal):
        return None

    async def events(self, principal, start, end):
        return CalendarEventsResponse(events=[], daily_load=[])


def test_calendar_router_lifecycle(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(calendar, "_service", lambda request, session: CalendarServiceStub())
    connect = client.post(
        "/api/v1/integrations/calendar/yandex/connect",
        json={"email": "calendar@example.test", "password": "synthetic-app-password"},
    )
    assert connect.status_code == 200
    assert connect.json()["integration"]["provider"] == "yandex_calendar"
    assert client.post("/api/v1/integrations/calendar/yandex/verify").status_code == 200
    assert client.get("/api/v1/integrations/calendar/yandex/calendars").json() == {"calendars": []}
    assert (
        client.put(
            "/api/v1/integrations/calendar/yandex/selection",
            json={"calendar_ids": []},
        ).status_code
        == 200
    )
    assert client.post("/api/v1/integrations/calendar/yandex/sync").status_code == 200
    scheduler = client.get("/api/v1/integrations/calendar/yandex/scheduler")
    assert scheduler.status_code == 200
    assert scheduler.json()["enabled"] is False
    assert scheduler.json()["active"] is False
    assert (
        client.get(
            "/api/v1/calendar/events",
            params={"start": "2026-12-10T00:00:00Z", "end": "2026-12-17T00:00:00Z"},
        ).status_code
        == 200
    )
    assert client.delete("/api/v1/integrations/calendar/yandex").status_code == 204


class CalendarFailureStub(CalendarServiceStub):
    async def verify(self, principal):
        raise CalendarAuthenticationError("private upstream body")

    async def sync(self, principal, workflow=None):
        raise CalendarRateLimitError("private upstream body")


def test_calendar_router_safe_errors(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(calendar, "_service", lambda request, session: CalendarFailureStub())
    verify = client.post("/api/v1/integrations/calendar/yandex/verify")
    assert verify.status_code == 502
    assert verify.json()["error"]["message"] == "Calendar authentication failed."
    assert "private upstream body" not in verify.text
    sync = client.post("/api/v1/integrations/calendar/yandex/sync")
    assert sync.status_code == 429
    assert "private upstream body" not in sync.text
