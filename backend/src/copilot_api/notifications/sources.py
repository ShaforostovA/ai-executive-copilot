"""Read models and notification sources built on already stored data.

Sources only *enqueue* outbox rows (deduplicated); they never call Telegram or GigaChat and do
not modify mail/calendar tables owned by other modules.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import AnalysisResult, Connection, SourceMessage
from copilot_api.notifications.categories import (
    URGENT_SCORE,
    NotificationCategory,
    local_now,
)
from copilot_api.notifications.outbox import enqueue
from copilot_api.notifications.settings_service import (
    NotificationSettings,
    category_allowed,
    parse_hhmm,
    to_model,
)
from copilot_api.telegram.models import (
    NotificationSettingsRecord,
    NotificationState,
    TelegramLink,
)

PROBLEM_STATUSES = ("ERROR", "DEGRADED")
# Analyses whose transaction committed slightly after a newer one are still picked up; the
# outbox dedup key prevents double enqueueing.
WATERMARK_LOOKBACK = timedelta(minutes=2)


@dataclass(frozen=True)
class EventItem:
    analysis_id: UUID
    source_id: UUID
    score: int
    summary: str
    importance_reason: str
    next_step: str
    title: str
    source_type: str
    source_timestamp: datetime
    created_at: datetime


@dataclass(frozen=True)
class IntegrationProblem:
    connection_id: UUID
    provider: str
    status: str
    detail: str


@dataclass(frozen=True)
class Meeting:
    title: str
    start_at: datetime
    end_at: datetime


@dataclass(frozen=True)
class Agenda:
    available: bool
    meetings: tuple[Meeting, ...] = ()
    conflicts: tuple[tuple[Meeting, Meeting], ...] = ()
    reason: str | None = None


class CalendarAgendaSource(Protocol):
    """Extension point for RC4 calendar data (meetings and schedule conflicts)."""

    async def agenda(
        self, organization_id: UUID, owner_id: UUID, start: datetime, end: datetime
    ) -> Agenda: ...


class UnavailableCalendarSource:
    """Honest placeholder until the RC4 calendar contract is merged. Never invents meetings."""

    reason = "Календарь еще не подключен к уведомлениям."

    async def agenda(
        self, organization_id: UUID, owner_id: UUID, start: datetime, end: datetime
    ) -> Agenda:
        return Agenda(available=False, reason=self.reason)


def _to_item(analysis: AnalysisResult, source: SourceMessage) -> EventItem:
    return EventItem(
        analysis_id=analysis.id,
        source_id=source.id,
        score=analysis.score,
        summary=analysis.summary,
        importance_reason=analysis.importance_reason,
        next_step=analysis.next_step,
        title=source.title,
        source_type=source.source_type,
        source_timestamp=source.source_timestamp,
        created_at=analysis.created_at,
    )


def _owner_query(organization_id: UUID, owner_id: UUID):
    return (
        select(AnalysisResult, SourceMessage)
        .join(SourceMessage, AnalysisResult.source_message_id == SourceMessage.id)
        .where(
            AnalysisResult.organization_id == organization_id,
            AnalysisResult.owner_id == owner_id,
            SourceMessage.organization_id == organization_id,
            SourceMessage.owner_id == owner_id,
        )
    )


class EventReader:
    """Owner-scoped queries over saved analyses (no AI calls)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def item(
        self, organization_id: UUID, owner_id: UUID, analysis_id: UUID
    ) -> EventItem | None:
        row = (
            await self.session.execute(
                _owner_query(organization_id, owner_id).where(AnalysisResult.id == analysis_id)
            )
        ).one_or_none()
        return _to_item(*row) if row else None

    async def top(
        self,
        organization_id: UUID,
        owner_id: UUID,
        *,
        min_score: int,
        limit: int,
        created_since: datetime | None = None,
    ) -> list[EventItem]:
        query = _owner_query(organization_id, owner_id).where(AnalysisResult.score >= min_score)
        if created_since is not None:
            query = query.where(AnalysisResult.created_at >= created_since)
        query = query.order_by(AnalysisResult.score.desc(), AnalysisResult.created_at.desc())
        rows = (await self.session.execute(query.limit(limit))).all()
        return [_to_item(*row) for row in rows]

    async def received_between(
        self,
        organization_id: UUID,
        owner_id: UUID,
        start: datetime,
        end: datetime,
        limit: int = 10,
    ) -> list[EventItem]:
        query = (
            _owner_query(organization_id, owner_id)
            .where(SourceMessage.source_timestamp >= start, SourceMessage.source_timestamp < end)
            .order_by(AnalysisResult.score.desc(), SourceMessage.source_timestamp.desc())
            .limit(limit)
        )
        return [_to_item(*row) for row in (await self.session.execute(query)).all()]

    async def score_counts(
        self,
        organization_id: UUID,
        owner_id: UUID,
        created_since: datetime | None = None,
    ) -> dict[str, int]:
        bands = {
            "critical": AnalysisResult.score >= 80,
            "high": and_(AnalysisResult.score >= 60, AnalysisResult.score < 80),
            "medium": and_(AnalysisResult.score >= 40, AnalysisResult.score < 60),
            "low": AnalysisResult.score < 40,
        }
        columns = [func.count().filter(condition).label(name) for name, condition in bands.items()]
        query = select(*columns).where(
            AnalysisResult.organization_id == organization_id,
            AnalysisResult.owner_id == owner_id,
        )
        if created_since is not None:
            query = query.where(AnalysisResult.created_at >= created_since)
        row = (await self.session.execute(query)).one()
        return {name: int(value or 0) for name, value in zip(bands, row, strict=True)}

    async def integration_problems(
        self, organization_id: UUID, owner_id: UUID
    ) -> list[IntegrationProblem]:
        rows = (
            (
                await self.session.execute(
                    select(Connection).where(
                        Connection.organization_id == organization_id,
                        Connection.owner_id == owner_id,
                        Connection.status.in_(PROBLEM_STATUSES),
                    )
                )
            )
            .scalars()
            .all()
        )
        return [IntegrationProblem(row.id, row.provider, row.status, row.detail) for row in rows]

    async def integrations(self, organization_id: UUID, owner_id: UUID) -> list[Connection]:
        return list(
            (
                await self.session.execute(
                    select(Connection)
                    .where(
                        Connection.organization_id == organization_id,
                        Connection.owner_id == owner_id,
                    )
                    .order_by(Connection.provider)
                )
            )
            .scalars()
            .all()
        )


@dataclass(frozen=True)
class LinkedOwner:
    organization_id: UUID
    owner_id: UUID
    settings: NotificationSettings
    linked_at: datetime | None
    watermark_at: datetime | None
    watermark_id: UUID | None
    last_morning_digest_on: object
    last_evening_summary_on: object


async def linked_owners(session: AsyncSession) -> list[LinkedOwner]:
    rows = (
        await session.execute(
            select(TelegramLink, NotificationSettingsRecord, NotificationState)
            .outerjoin(
                NotificationSettingsRecord,
                and_(
                    NotificationSettingsRecord.organization_id == TelegramLink.organization_id,
                    NotificationSettingsRecord.owner_id == TelegramLink.owner_id,
                ),
            )
            .outerjoin(
                NotificationState,
                and_(
                    NotificationState.organization_id == TelegramLink.organization_id,
                    NotificationState.owner_id == TelegramLink.owner_id,
                ),
            )
            .where(TelegramLink.status == "ACTIVE")
        )
    ).all()
    return [
        LinkedOwner(
            organization_id=link.organization_id,
            owner_id=link.owner_id,
            settings=to_model(record),
            linked_at=link.linked_at,
            watermark_at=state.analysis_watermark_at if state else None,
            watermark_id=state.analysis_watermark_id if state else None,
            last_morning_digest_on=state.last_morning_digest_on if state else None,
            last_evening_summary_on=state.last_evening_summary_on if state else None,
        )
        for link, record, state in rows
    ]


def analysis_category(score: int) -> NotificationCategory:
    return (
        NotificationCategory.URGENT_EMAIL
        if score >= URGENT_SCORE
        else NotificationCategory.IMPORTANT_EVENT
    )


class AnalysisNotificationSource:
    """Turns new `analysis_results` of linked owners into outbox rows."""

    def __init__(self, batch_size: int = 100) -> None:
        self.batch_size = batch_size

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        start_at = owner.watermark_at or now
        query = (
            _owner_query(owner.organization_id, owner.owner_id)
            .where(AnalysisResult.created_at > start_at - WATERMARK_LOOKBACK)
            .where(AnalysisResult.created_at >= (owner.linked_at or start_at))
            .order_by(AnalysisResult.created_at, AnalysisResult.id)
            .limit(self.batch_size)
        )
        rows = (await session.execute(query)).all()
        if owner.watermark_at is None:
            await self._advance(session, owner, now, None)
            await session.commit()
            return 0
        enqueued = 0
        last: tuple[datetime, UUID] | None = None
        for analysis, _source in rows:
            last = (analysis.created_at, analysis.id)
            category = analysis_category(analysis.score)
            if not category_allowed(owner.settings, category, analysis.score):
                continue
            created = await enqueue(
                session,
                owner.organization_id,
                owner.owner_id,
                category,
                f"analysis:{analysis.id}",
                {"analysis_id": str(analysis.id), "score": analysis.score},
                now,
            )
            enqueued += int(created is not None)
        if last is not None:
            await self._advance(session, owner, last[0], last[1])
        await session.commit()
        return enqueued

    @staticmethod
    async def _advance(
        session: AsyncSession, owner: LinkedOwner, at: datetime, analysis_id: UUID | None
    ) -> None:
        state = NotificationState
        newer = state.analysis_watermark_at < at
        if analysis_id is not None:
            newer = or_(
                newer,
                and_(
                    state.analysis_watermark_at == at,
                    or_(
                        state.analysis_watermark_id.is_(None),
                        state.analysis_watermark_id < analysis_id,
                    ),
                ),
            )
        result = await session.execute(
            update(state)
            .where(
                state.organization_id == owner.organization_id,
                state.owner_id == owner.owner_id,
                newer,
            )
            .values(
                analysis_watermark_at=at, analysis_watermark_id=analysis_id, updated_at=func.now()
            )
        )
        if result.rowcount == 0 and owner.watermark_at is None:
            session.add(
                NotificationState(
                    organization_id=owner.organization_id,
                    owner_id=owner.owner_id,
                    analysis_watermark_at=at,
                    analysis_watermark_id=analysis_id,
                )
            )


class IntegrationErrorSource:
    """One notification per connection, status and local day while a problem persists."""

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        if not owner.settings.integration_errors_enabled:
            return 0
        problems = await EventReader(session).integration_problems(
            owner.organization_id, owner.owner_id
        )
        day = local_now(owner.settings.timezone, now).date().isoformat()
        enqueued = 0
        for problem in problems:
            created = await enqueue(
                session,
                owner.organization_id,
                owner.owner_id,
                NotificationCategory.INTEGRATION_ERROR,
                f"integration:{problem.connection_id}:{problem.status}:{day}",
                {"connection_id": str(problem.connection_id), "status": problem.status},
                now,
            )
            enqueued += int(created is not None)
        await session.commit()
        return enqueued


DIGEST_GRACE = timedelta(hours=3)


class DigestScheduler:
    """Enqueues at most one morning digest and one evening summary per owner per local day."""

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        local = local_now(owner.settings.timezone, now)
        enqueued = 0
        plans = (
            (
                NotificationCategory.MORNING_DIGEST,
                owner.settings.morning_digest_enabled,
                owner.settings.morning_digest_time,
                owner.last_morning_digest_on,
                "last_morning_digest_on",
                "morning",
            ),
            (
                NotificationCategory.EVENING_SUMMARY,
                owner.settings.evening_summary_enabled,
                owner.settings.evening_summary_time,
                owner.last_evening_summary_on,
                "last_evening_summary_on",
                "evening",
            ),
        )
        for category, enabled, at, last_on, column, kind in plans:
            if not enabled or last_on == local.date():
                continue
            scheduled = datetime.combine(local.date(), parse_hhmm(at), tzinfo=local.tzinfo)
            if not scheduled <= local < scheduled + DIGEST_GRACE:
                continue
            created = await enqueue(
                session,
                owner.organization_id,
                owner.owner_id,
                category,
                f"digest:{kind}:{local.date().isoformat()}",
                {"date": local.date().isoformat(), "kind": kind},
                now,
            )
            await session.execute(
                update(NotificationState)
                .where(
                    NotificationState.organization_id == owner.organization_id,
                    NotificationState.owner_id == owner.owner_id,
                )
                .values({column: local.date(), "updated_at": now})
            )
            enqueued += int(created is not None)
        await session.commit()
        return enqueued


def utc_now() -> datetime:
    return datetime.now(UTC)
