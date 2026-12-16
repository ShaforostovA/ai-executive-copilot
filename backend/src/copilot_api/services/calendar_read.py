from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import (
    AnalysisResult,
    CalendarCollection,
    CalendarEventRecord,
)
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.calendar import (
    CalendarEventsResponse,
    CalendarEventView,
    DailyCalendarLoad,
)


class CalendarIntegrationError(Exception):
    pass


async def read_calendar_events(
    session: AsyncSession,
    principal: Principal,
    start: datetime,
    end: datetime,
    now: datetime | None = None,
    selected_only: bool = False,
) -> CalendarEventsResponse:
    if start >= end:
        raise CalendarIntegrationError("Calendar range is invalid.")
    query = (
        select(CalendarEventRecord, CalendarCollection)
        .join(CalendarCollection, CalendarEventRecord.calendar_id == CalendarCollection.id)
        .where(
            CalendarEventRecord.organization_id == principal.organization_id,
            CalendarEventRecord.owner_id == principal.user_id,
            CalendarEventRecord.start_at < end,
            or_(
                CalendarEventRecord.end_at > start,
                and_(
                    CalendarEventRecord.end_at == CalendarEventRecord.start_at,
                    CalendarEventRecord.start_at >= start,
                ),
            ),
            CalendarEventRecord.status != "CANCELLED",
        )
        .order_by(CalendarEventRecord.start_at, CalendarEventRecord.end_at)
    )
    if selected_only:
        query = query.where(CalendarCollection.selected.is_(True))
    rows = (await session.execute(query)).all()
    source_ids = [record.source_message_id for record, _ in rows if record.source_message_id]
    analysis_rows = (
        (
            await session.execute(
                select(AnalysisResult).where(
                    AnalysisResult.source_message_id.in_(source_ids),
                    AnalysisResult.organization_id == principal.organization_id,
                    AnalysisResult.owner_id == principal.user_id,
                )
            )
        )
        .scalars()
        .all()
        if source_ids
        else []
    )
    analyses = {analysis.source_message_id: analysis for analysis in analysis_rows}
    conflicts: dict[UUID, list[UUID]] = {record.id: [] for record, _ in rows}
    for index, (left, _) in enumerate(rows):
        for right, _ in rows[index + 1 :]:
            if left.start_at < right.end_at and left.end_at > right.start_at:
                conflicts[left.id].append(right.id)
                conflicts[right.id].append(left.id)
    daily: dict[date, tuple[int, int]] = {}
    for record, _ in rows:
        try:
            zone = ZoneInfo(record.time_zone)
        except ZoneInfoNotFoundError:
            zone = UTC
        local_date = record.start_at.astimezone(zone).date()
        count, minutes = daily.get(local_date, (0, 0))
        duration = max(0, int((record.end_at - record.start_at).total_seconds() // 60))
        daily[local_date] = (count + 1, minutes + duration)
    effective_now = now or datetime.now(UTC)
    deadline_ids = [
        record.id
        for record, _ in rows
        if _deadline_candidate(record.summary)
        and effective_now <= record.start_at <= effective_now + timedelta(hours=72)
    ]
    conflict_count = sum(len(value) for value in conflicts.values()) // 2
    total_minutes = sum(value[1] for value in daily.values())
    schedule_summary = (
        f"Событий: {len(rows)}; занято {total_minutes} мин.; "
        f"конфликтов: {conflict_count}; ближайших дедлайнов: {len(deadline_ids)}."
        if rows
        else "Нет событий."
    )
    return CalendarEventsResponse(
        events=[
            CalendarEventView(
                event_id=record.id,
                calendar_id=collection.calendar_id,
                uid=record.uid,
                occurrence_id=record.occurrence_id,
                summary=record.summary,
                description=record.description,
                location=record.location,
                start_at=record.start_at,
                end_at=record.end_at,
                time_zone=record.time_zone,
                all_day=record.all_day,
                status=record.status,
                conflict_event_ids=conflicts[record.id],
                source_id=record.source_message_id,
                score=(
                    analyses[record.source_message_id].score
                    if record.source_message_id in analyses
                    else None
                ),
                ai_summary=(
                    analyses[record.source_message_id].summary
                    if record.source_message_id in analyses
                    else None
                ),
                importance_reason=(
                    analyses[record.source_message_id].importance_reason
                    if record.source_message_id in analyses
                    else None
                ),
                next_step=(
                    analyses[record.source_message_id].next_step
                    if record.source_message_id in analyses
                    else None
                ),
            )
            for record, collection in rows
        ],
        daily_load=[
            DailyCalendarLoad(date=day, event_count=value[0], total_minutes=value[1])
            for day, value in sorted(daily.items())
        ],
        schedule_summary=schedule_summary,
        deadline_event_ids=deadline_ids,
    )


def _deadline_candidate(summary: str) -> bool:
    normalized = summary.casefold()
    return any(
        marker in normalized
        for marker in ("дедлайн", "срок", "сдать", "deadline", "отчет", "report")
    )
