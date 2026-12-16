from datetime import datetime

from pydantic import BaseModel, Field


class CalendarInfo(BaseModel):
    calendar_id: str
    href: str
    name: str
    color: str | None = None
    sync_token: str | None = None


class CalendarEvent(BaseModel):
    uid: str
    calendar_id: str
    resource_href: str
    etag: str | None = None
    recurrence_id: str | None = None
    summary: str
    description: str | None = None
    location: str | None = None
    start_at: datetime
    end_at: datetime
    time_zone: str
    all_day: bool = False
    status: str = "CONFIRMED"
    recurrence_rule: str | None = None
    excluded_instances: set[str] = Field(default_factory=set)
    sequence: int = 0
    last_modified: datetime | None = None

    @property
    def occurrence_id(self) -> str:
        return f"{self.uid}:{self.recurrence_id or 'master'}"


class CalendarBatch(BaseModel):
    events: list[CalendarEvent] = Field(default_factory=list)
    deleted_hrefs: list[str] = Field(default_factory=list)
    sync_tokens: dict[str, str | None] = Field(default_factory=dict)
    full_sync_calendar_ids: set[str] = Field(default_factory=set)


class CalendarError(Exception):
    pass


class CalendarAuthenticationError(CalendarError):
    pass


class CalendarNetworkError(CalendarError):
    pass


class CalendarResponseError(CalendarError):
    pass


class CalendarRateLimitError(CalendarError):
    pass


class CalendarSyncTokenError(CalendarError):
    pass
