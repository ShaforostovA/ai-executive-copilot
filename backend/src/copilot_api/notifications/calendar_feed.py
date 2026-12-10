"""Calendar data for RC5 notifications, following docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md (RC4).

RC5 does not import or modify RC4 tables directly. A `CalendarFeed` returns a snapshot in the
shape of the RC4 `CalendarEventsResponse` contract (`GET /api/v1/calendar/events`):
occurrences with `event_id`, `occurrence_id`, UTC `start_at`/`end_at`, `time_zone`,
`source_id`, optional `score`/AI fields, `conflict_event_ids`, plus `deadline_event_ids` and
`daily_load`. Event descriptions are dropped on parsing and never reach Telegram.
"""

import hashlib
import importlib
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import Connection

logger = logging.getLogger(__name__)

CALENDAR_PROVIDER = "yandex_calendar"
CALENDAR_NOT_MERGED = "Календарь RC4 еще не объединен с уведомлениями RC5."
CALENDAR_NOT_CONNECTED = "Яндекс Календарь не подключен."
# Extra margin around the notification horizon when re-reading an occurrence for validation.
CALENDAR_HORIZON_PADDING = timedelta(days=1)


@dataclass(frozen=True)
class CalendarOccurrence:
    event_id: UUID
    occurrence_id: str
    uid: str
    source_id: UUID | None
    summary: str
    location: str | None
    start_at: datetime
    end_at: datetime
    time_zone: str
    all_day: bool
    status: str
    conflict_event_ids: tuple[UUID, ...] = ()
    score: int | None = None
    ai_summary: str | None = None
    importance_reason: str | None = None
    next_step: str | None = None

    @property
    def identity(self) -> str:
        """Stable per occurrence (recurring events included), bounded length for dedup keys."""
        base = str(self.source_id or self.event_id)
        digest = hashlib.sha256(self.occurrence_id.encode()).hexdigest()[:16]
        return f"{base}:{digest}"

    @property
    def version(self) -> str:
        """Changes when the occurrence is rescheduled; unchanged events keep their version."""
        return f"{int(self.start_at.timestamp())}-{int(self.end_at.timestamp())}"


@dataclass(frozen=True)
class DailyLoad:
    day: date
    event_count: int
    total_minutes: int


@dataclass(frozen=True)
class CalendarSnapshot:
    available: bool
    occurrences: tuple[CalendarOccurrence, ...] = ()
    deadline_event_ids: frozenset[UUID] = frozenset()
    daily_load: tuple[DailyLoad, ...] = ()
    schedule_summary: str | None = None
    reason: str | None = None
    # True when the calendar could not be read right now (database error, RC4 failure); queued
    # reminders are then retried instead of cancelled.
    transient: bool = False
    _index: dict[UUID, CalendarOccurrence] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._index.update({item.event_id: item for item in self.occurrences})

    def get(self, event_id: UUID) -> CalendarOccurrence | None:
        return self._index.get(event_id)

    def active(self) -> list[CalendarOccurrence]:
        return [item for item in self.occurrences if item.status != "CANCELLED"]

    def deadlines(self) -> list[CalendarOccurrence]:
        return [item for item in self.active() if item.event_id in self.deadline_event_ids]

    def conflict_pairs(self) -> list[tuple[CalendarOccurrence, CalendarOccurrence]]:
        """Each conflicting pair once, in canonical order of event IDs.

        All-day events (vacations, birthdays) are not treated as conflicts: RC4 reports them as
        overlapping every meeting of the day, which would only produce noise.
        """
        pairs: dict[tuple[str, str], tuple[CalendarOccurrence, CalendarOccurrence]] = {}
        for item in self.active():
            if item.all_day:
                continue
            for other_id in item.conflict_event_ids:
                other = self.get(other_id)
                if (
                    other is None
                    or other_id == item.event_id
                    or other.all_day
                    or other.status == "CANCELLED"
                ):
                    continue
                first, second = sorted((item, other), key=lambda value: str(value.event_id))
                pairs[(str(first.event_id), str(second.event_id))] = (first, second)
        return [pairs[key] for key in sorted(pairs)]


def unavailable(reason: str, *, transient: bool = False) -> CalendarSnapshot:
    return CalendarSnapshot(available=False, reason=reason, transient=transient)


def _uuid(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Calendar timestamps must be timezone-aware (UTC).")
    return parsed


def parse_contract_payload(payload: Mapping[str, Any]) -> CalendarSnapshot:
    """Parse a `CalendarEventsResponse` (RC4 contract) into a snapshot."""
    occurrences = tuple(
        CalendarOccurrence(
            event_id=_uuid(event["event_id"]),
            occurrence_id=str(event["occurrence_id"]),
            uid=str(event["uid"]),
            source_id=_uuid(event["source_id"]) if event.get("source_id") else None,
            summary=str(event.get("summary") or ""),
            location=event.get("location"),
            start_at=_datetime(event["start_at"]),
            end_at=_datetime(event["end_at"]),
            time_zone=str(event.get("time_zone") or "UTC"),
            all_day=bool(event.get("all_day")),
            status=str(event.get("status") or "CONFIRMED"),
            conflict_event_ids=tuple(_uuid(item) for item in event.get("conflict_event_ids") or ()),
            score=event.get("score"),
            ai_summary=event.get("ai_summary"),
            importance_reason=event.get("importance_reason"),
            next_step=event.get("next_step"),
        )
        for event in payload.get("events") or ()
    )
    load = tuple(
        DailyLoad(
            day=item["date"]
            if isinstance(item["date"], date)
            else date.fromisoformat(str(item["date"])),
            event_count=int(item["event_count"]),
            total_minutes=int(item["total_minutes"]),
        )
        for item in payload.get("daily_load") or ()
    )
    return CalendarSnapshot(
        available=True,
        occurrences=occurrences,
        deadline_event_ids=frozenset(
            _uuid(item) for item in payload.get("deadline_event_ids") or ()
        ),
        daily_load=load,
        schedule_summary=payload.get("schedule_summary"),
    )


class CalendarFeed(Protocol):
    @property
    def integrated(self) -> bool:
        """Whether RC4 calendar data can be read at all in this deployment."""
        ...

    async def snapshot(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        start: datetime,
        end: datetime,
    ) -> CalendarSnapshot: ...


class UnavailableCalendarFeed:
    """Honest placeholder: never invents meetings, conflicts or deadlines."""

    integrated = False

    def __init__(self, reason: str = CALENDAR_NOT_MERGED) -> None:
        self.reason = reason

    async def snapshot(self, session, organization_id, owner_id, start, end) -> CalendarSnapshot:
        return unavailable(self.reason)


def _in_window(start_at: datetime, end_at: datetime, start: datetime, end: datetime) -> bool:
    # Same window rule as RC4 CalendarService.events (zero-length events included).
    return start_at < end and (end_at > start or (end_at == start_at and start_at >= start))


class FixtureCalendarFeed:
    """Mock fixtures in RC4 contract shape, for tests and local demo (no CalDAV)."""

    integrated = True

    def __init__(
        self, payloads: Mapping[tuple[UUID, UUID], Mapping[str, Any]] | None = None
    ) -> None:
        self.payloads: dict[tuple[UUID, UUID], Mapping[str, Any]] = dict(payloads or {})

    def set(self, organization_id: UUID, owner_id: UUID, payload: Mapping[str, Any]) -> None:
        self.payloads[(organization_id, owner_id)] = payload

    async def snapshot(self, session, organization_id, owner_id, start, end) -> CalendarSnapshot:
        payload = self.payloads.get((organization_id, owner_id))
        if payload is None:
            return unavailable(CALENDAR_NOT_CONNECTED)
        parsed = parse_contract_payload(payload)
        occurrences = tuple(
            item
            for item in parsed.occurrences
            if _in_window(item.start_at, item.end_at, start, end)
        )
        visible = {item.event_id for item in occurrences}
        return CalendarSnapshot(
            available=True,
            occurrences=occurrences,
            deadline_event_ids=frozenset(parsed.deadline_event_ids & visible),
            daily_load=parsed.daily_load,
            schedule_summary=parsed.schedule_summary,
        )


class RC4CalendarFeed:
    """Reads RC4 data through RC4's own `CalendarService.events` (owner-scoped PostgreSQL read).

    `events()` only uses the database session and the principal's organization/user IDs, so no
    CalDAV client or credentials are constructed. When RC4 is not merged the feed reports
    unavailability. Integration seam: replace with a public RC4 read function once available.
    """

    def __init__(self) -> None:
        try:
            module = importlib.import_module("copilot_api.services.calendar")
            self._events = module.CalendarService.events
        except (ImportError, AttributeError):
            self._events = None

    @property
    def integrated(self) -> bool:
        return self._events is not None

    async def snapshot(self, session, organization_id, owner_id, start, end) -> CalendarSnapshot:
        if self._events is None:
            return unavailable(CALENDAR_NOT_MERGED)
        connected = (
            await session.execute(
                select(Connection.id).where(
                    Connection.organization_id == organization_id,
                    Connection.owner_id == owner_id,
                    Connection.provider == CALENDAR_PROVIDER,
                )
            )
        ).first()
        if connected is None:
            return unavailable(CALENDAR_NOT_CONNECTED)
        end = max(end, start + timedelta(seconds=1))  # RC4 rejects empty ranges
        principal = SimpleNamespace(organization_id=organization_id, user_id=owner_id)
        reader = SimpleNamespace(session=session)
        try:
            response = await self._events(reader, principal, start, end)
        except Exception as error:  # noqa: BLE001 - calendar problems must not stop notifications
            logger.warning("Calendar snapshot failed: %s", type(error).__name__)
            return unavailable("Календарь временно недоступен.", transient=True)
        return parse_contract_payload(response.model_dump(mode="json"))


def default_calendar_feed() -> CalendarFeed:
    feed = RC4CalendarFeed()
    return feed if feed.integrated else UnavailableCalendarFeed()
