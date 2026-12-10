from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr

from copilot_api.schemas.dashboard import IntegrationStatus


class YandexCalendarConnectRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr


class YandexCalendarConnectResponse(BaseModel):
    integration: IntegrationStatus


class CalendarCollectionView(BaseModel):
    calendar_id: str
    name: str
    color: str | None
    selected: bool


class CalendarListResponse(BaseModel):
    calendars: list[CalendarCollectionView]


class CalendarSelectionRequest(BaseModel):
    calendar_ids: list[str] = Field(default_factory=list, max_length=50)


class CalendarSyncResponse(BaseModel):
    connection_id: UUID
    imported_events: int
    updated_events: int
    deleted_events: int
    analyzed_events: int
    range_start: datetime
    range_end: datetime


class CalendarSchedulerStatus(BaseModel):
    enabled: bool
    active: bool
    interval_seconds: int
    max_concurrent_syncs: int


class CalendarEventView(BaseModel):
    event_id: UUID
    calendar_id: str
    uid: str
    occurrence_id: str
    summary: str
    description: str | None
    location: str | None
    start_at: datetime
    end_at: datetime
    time_zone: str
    all_day: bool
    status: str
    conflict_event_ids: list[UUID]
    source_id: UUID | None
    score: int | None = None
    ai_summary: str | None = None
    importance_reason: str | None = None
    next_step: str | None = None


class DailyCalendarLoad(BaseModel):
    date: date
    event_count: int
    total_minutes: int


class CalendarEventsResponse(BaseModel):
    events: list[CalendarEventView]
    daily_load: list[DailyCalendarLoad]
    schedule_summary: str = "Нет событий."
    deadline_event_ids: list[UUID] = Field(default_factory=list)
