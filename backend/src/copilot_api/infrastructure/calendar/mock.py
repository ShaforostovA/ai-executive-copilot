from datetime import UTC, datetime, timedelta

from copilot_api.infrastructure.calendar.models import (
    CalendarBatch,
    CalendarEvent,
    CalendarInfo,
)
from copilot_api.infrastructure.calendar.provider import CalendarProvider
from copilot_api.schemas.common import DataOrigin


class MockCalendarProvider(CalendarProvider):
    data_origin = DataOrigin.DEMO

    def __init__(self) -> None:
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        self.calendars = [
            CalendarInfo(
                calendar_id="mock-work",
                href="https://caldav.mock/calendars/work/",
                name="DEMO: Рабочий календарь",
                sync_token="mock-work-v1",
            ),
            CalendarInfo(
                calendar_id="mock-personal",
                href="https://caldav.mock/calendars/personal/",
                name="DEMO: Личный календарь",
                sync_token="mock-personal-v1",
            ),
        ]
        self.events = [
            CalendarEvent(
                uid="mock-strategy",
                calendar_id="mock-work",
                resource_href="https://caldav.mock/calendars/work/strategy.ics",
                etag="strategy-v1",
                summary="DEMO: Стратегическая сессия",
                description="Synthetic quarterly strategy discussion; no real calendar is connected.",
                location="DEMO meeting room",
                start_at=now + timedelta(days=1, hours=2),
                end_at=now + timedelta(days=1, hours=3),
                time_zone="UTC",
                sequence=1,
            ),
            CalendarEvent(
                uid="mock-review",
                calendar_id="mock-work",
                resource_href="https://caldav.mock/calendars/work/review.ics",
                etag="review-v1",
                summary="DEMO: Пересекающееся ревью",
                description="Synthetic overlapping review for local conflict testing.",
                start_at=now + timedelta(days=1, hours=2, minutes=30),
                end_at=now + timedelta(days=1, hours=3, minutes=30),
                time_zone="UTC",
                sequence=1,
            ),
            CalendarEvent(
                uid="mock-weekly",
                calendar_id="mock-personal",
                resource_href="https://caldav.mock/calendars/personal/weekly.ics",
                etag="weekly-v1",
                summary="DEMO: Еженедельная подготовка",
                description="Synthetic recurring event.",
                start_at=now + timedelta(days=2),
                end_at=now + timedelta(days=2, minutes=30),
                time_zone="UTC",
                recurrence_rule="FREQ=WEEKLY;COUNT=4",
                sequence=1,
            ),
        ]
        self.deleted_hrefs: set[str] = set()
        self.list_calls = 0
        self.fetch_calls = 0

    async def list_calendars(self, username: str, password: str) -> list[CalendarInfo]:
        self.list_calls += 1
        return [calendar.model_copy(deep=True) for calendar in self.calendars]

    async def fetch_events(
        self,
        username: str,
        password: str,
        calendars: list[CalendarInfo],
        start: datetime,
        end: datetime,
    ) -> CalendarBatch:
        self.fetch_calls += 1
        selected = {calendar.calendar_id for calendar in calendars}
        events = [
            event.model_copy(deep=True)
            for event in self.events
            if event.calendar_id in selected
            and event.resource_href not in self.deleted_hrefs
            and event.start_at < end
            and event.end_at > start
        ]
        return CalendarBatch(
            events=events,
            deleted_hrefs=[
                href
                for href in self.deleted_hrefs
                if any(
                    event.resource_href == href and event.calendar_id in selected
                    for event in self.events
                )
            ],
            sync_tokens={calendar.calendar_id: calendar.sync_token for calendar in calendars},
            full_sync_calendar_ids=selected,
        )
