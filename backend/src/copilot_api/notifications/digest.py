"""Deterministic morning digest and evening summary built from stored data (no GigaChat)."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.notifications.calendar_feed import CalendarFeed, UnavailableCalendarFeed
from copilot_api.notifications.categories import local_now
from copilot_api.notifications.rendering import DigestData
from copilot_api.notifications.settings_service import NotificationSettings
from copilot_api.notifications.sources import EventReader

DIGEST_TOP_ITEMS = 5


def local_day_bounds(timezone: str, now: datetime) -> tuple[datetime, datetime]:
    local = local_now(timezone, now)
    start = datetime.combine(local.date(), time(0, 0), tzinfo=local.tzinfo)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


class DigestService:
    def __init__(
        self,
        session: AsyncSession,
        calendar: CalendarFeed | None = None,
    ) -> None:
        self.session = session
        self.reader = EventReader(session)
        self.calendar = calendar or UnavailableCalendarFeed()

    async def build(
        self,
        organization_id: UUID,
        owner_id: UUID,
        settings: NotificationSettings,
        kind: str,
        now: datetime | None = None,
    ) -> DigestData:
        now = now or datetime.now(UTC)
        day_start, day_end = local_day_bounds(settings.timezone, now)
        if kind == "morning":
            since = now - timedelta(hours=24)
            period = "за последние 24 часа"
        else:
            since = day_start
            period = "за сегодня"
        counts = await self.reader.score_counts(organization_id, owner_id, since)
        top = await self.reader.top(
            organization_id,
            owner_id,
            min_score=settings.min_score,
            limit=DIGEST_TOP_ITEMS,
            created_since=since,
        )
        problems = await self.reader.integration_problems(organization_id, owner_id)
        # Morning: the rest of today; evening: tomorrow (what to prepare for).
        if kind == "morning":
            agenda_start, agenda_end = now, day_end
        else:
            agenda_start, agenda_end = day_end, day_end + timedelta(days=1)
        # Deadlines are flagged by RC4 up to 72 hours ahead, so read that far.
        agenda_deadline_end = max(agenda_end, now + timedelta(hours=72))
        calendar = await self.calendar.snapshot(
            self.session,
            organization_id,
            owner_id,
            agenda_start,
            agenda_deadline_end,
        )
        email_deadlines = await self.reader.upcoming_email_deadlines(
            organization_id, owner_id, agenda_start, agenda_deadline_end
        )
        return DigestData(
            kind=kind,
            period_label=period,
            counts=counts,
            top=top,
            problems=problems,
            calendar=calendar,
            meetings_until=agenda_end,
            email_deadlines=email_deadlines,
        )
