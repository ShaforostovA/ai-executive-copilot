"""Read models and notification sources built on already stored data.

Sources only *enqueue* outbox rows (deduplicated); they never call Telegram or GigaChat and do
not modify mail/calendar tables owned by other modules.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Uuid, and_, func, literal, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import (
    AnalysisResult,
    Connection,
    SourceMessage,
    User,
    selected_source,
)
from copilot_api.notifications.calendar_feed import (
    CALENDAR_HORIZON_PADDING,
    CALENDAR_PROVIDER,
    CalendarFeed,
    CalendarOccurrence,
    CalendarSnapshot,
)
from copilot_api.notifications.categories import (
    CALENDAR_CATEGORIES,
    EMAIL_SOURCE_TYPES,
    URGENT_SCORE,
    DeliveryError,
    DeliveryStatus,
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
    NotificationOutbox,
    NotificationSettingsRecord,
    NotificationState,
    TelegramLink,
)

PROBLEM_STATUSES = ("ERROR", "DEGRADED")
# Analyses whose transaction committed slightly after a newer one are still picked up; the
# outbox dedup key prevents double enqueueing.
WATERMARK_LOOKBACK = timedelta(minutes=2)
_ZERO_UUID = UUID(int=0)
_QUEUED = (
    DeliveryStatus.PENDING.value,
    DeliveryStatus.DEFERRED.value,
    DeliveryStatus.RETRY.value,
)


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
    deadline_at: datetime | None = None
    deadline_text: str | None = None


@dataclass(frozen=True)
class IntegrationProblem:
    connection_id: UUID
    provider: str
    status: str
    detail: str


def _to_item(analysis: AnalysisResult, source: SourceMessage) -> EventItem:
    return EventItem(
        analysis_id=analysis.id,
        source_id=source.id,
        score=(analysis.score if source.manual_score is None else source.manual_score),
        summary=analysis.summary,
        importance_reason=analysis.importance_reason,
        next_step=analysis.next_step,
        title=source.title,
        source_type=source.source_type,
        source_timestamp=source.source_timestamp,
        created_at=analysis.created_at,
        deadline_at=analysis.deadline_at,
        deadline_text=analysis.deadline_text,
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
            SourceMessage.hidden.is_(False),
            selected_source(),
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

    async def email_deadline(
        self, organization_id: UUID, owner_id: UUID, analysis_id: UUID
    ) -> EventItem | None:
        row = (
            await self.session.execute(
                _owner_query(organization_id, owner_id).where(
                    AnalysisResult.id == analysis_id,
                    AnalysisResult.deadline_at.is_not(None),
                    SourceMessage.source_type.in_(EMAIL_SOURCE_TYPES),
                )
            )
        ).one_or_none()
        return _to_item(*row) if row else None

    async def upcoming_email_deadlines(
        self,
        organization_id: UUID,
        owner_id: UUID,
        start: datetime,
        end: datetime,
        *,
        limit: int = 20,
    ) -> list[EventItem]:
        query = (
            _owner_query(organization_id, owner_id)
            .where(
                AnalysisResult.deadline_at > start,
                AnalysisResult.deadline_at <= end,
                SourceMessage.source_type.in_(EMAIL_SOURCE_TYPES),
            )
            .order_by(AnalysisResult.deadline_at, AnalysisResult.id)
            .limit(limit)
        )
        return [_to_item(*row) for row in (await self.session.execute(query)).all()]

    async def top(
        self,
        organization_id: UUID,
        owner_id: UUID,
        *,
        min_score: int,
        limit: int,
        created_since: datetime | None = None,
    ) -> list[EventItem]:
        query = _owner_query(organization_id, owner_id).where(
            func.coalesce(SourceMessage.manual_score, AnalysisResult.score) >= min_score
        )
        if created_since is not None:
            query = query.where(AnalysisResult.created_at >= created_since)
        query = query.order_by(
            func.coalesce(SourceMessage.manual_score, AnalysisResult.score).desc(),
            AnalysisResult.created_at.desc(),
        )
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
            .order_by(
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score).desc(),
                SourceMessage.source_timestamp.desc(),
            )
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
            "critical": func.coalesce(SourceMessage.manual_score, AnalysisResult.score) >= 80,
            "high": and_(
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score) >= 60,
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score) < 80,
            ),
            "medium": and_(
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score) >= 40,
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score) < 60,
            ),
            "low": func.coalesce(SourceMessage.manual_score, AnalysisResult.score) < 40,
        }
        columns = [func.count().filter(condition).label(name) for name, condition in bands.items()]
        query = _owner_query(organization_id, owner_id).with_only_columns(*columns)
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
    weekdays: list[int] | None = None


async def linked_owners(session: AsyncSession) -> list[LinkedOwner]:
    rows = (
        await session.execute(
            select(TelegramLink, NotificationSettingsRecord, NotificationState, User.preferences)
            .select_from(TelegramLink)
            .join(
                User,
                and_(
                    User.id == TelegramLink.owner_id,
                    User.organization_id == TelegramLink.organization_id,
                ),
            )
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
            settings=to_model(record)
            if record or not prefs.get("timezone")
            else NotificationSettings(timezone=prefs["timezone"]),
            weekdays=prefs.get("weekdays"),
            linked_at=link.linked_at,
            watermark_at=state.analysis_watermark_at if state else None,
            watermark_id=state.analysis_watermark_id if state else None,
            last_morning_digest_on=state.last_morning_digest_on if state else None,
            last_evening_summary_on=state.last_evening_summary_on if state else None,
        )
        for link, record, state, prefs in rows
    ]


def analysis_category(score: int, source_type: str = "yandex_email") -> NotificationCategory:
    if source_type == CALENDAR_PROVIDER:
        return NotificationCategory.IMPORTANT_MEETING
    if score >= URGENT_SCORE and source_type in EMAIL_SOURCE_TYPES:
        return NotificationCategory.URGENT_EMAIL
    return NotificationCategory.IMPORTANT_EVENT


class AnalysisNotificationSource:
    """Turns new `analysis_results` of linked owners into outbox rows."""

    def __init__(self, batch_size: int = 100) -> None:
        self.batch_size = batch_size

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        if owner.watermark_at is None:
            await self._advance(session, owner, now, None)
            await session.commit()
            return 0
        floor = owner.linked_at or owner.watermark_at
        position = tuple_(AnalysisResult.created_at, AnalysisResult.id)
        watermark = tuple_(
            literal(owner.watermark_at), literal(owner.watermark_id or _ZERO_UUID, Uuid)
        )
        # New rows strictly after the watermark: these move the watermark forward.
        fresh = (
            await session.execute(
                _owner_query(owner.organization_id, owner.owner_id)
                .where(position > watermark, AnalysisResult.created_at >= floor)
                .order_by(AnalysisResult.created_at, AnalysisResult.id)
                .limit(self.batch_size)
            )
        ).all()
        # Late commits just behind the watermark that have no outbox row yet. Kept separate so
        # a burst of already handled rows can never fill the batch and stall the watermark.
        handled = select(NotificationOutbox.id).where(
            NotificationOutbox.organization_id == owner.organization_id,
            NotificationOutbox.owner_id == owner.owner_id,
            NotificationOutbox.dedup_key.in_(
                (
                    func.concat("analysis:", AnalysisResult.id),
                    func.concat("important_meeting:", SourceMessage.id, ":", AnalysisResult.id),
                )
            ),
        )
        late = (
            await session.execute(
                _owner_query(owner.organization_id, owner.owner_id)
                .where(
                    position <= watermark,
                    AnalysisResult.created_at > owner.watermark_at - WATERMARK_LOOKBACK,
                    AnalysisResult.created_at >= floor,
                    ~handled.exists(),
                )
                .order_by(AnalysisResult.created_at, AnalysisResult.id)
                .limit(self.batch_size)
            )
        ).all()
        enqueued = 0
        for analysis, source in [*late, *fresh]:
            enqueued += await self._enqueue(session, owner, analysis, source, now)
        if fresh:
            last = fresh[-1][0]
            await self._advance(session, owner, last.created_at, last.id)
        await session.commit()
        return enqueued

    @staticmethod
    async def _enqueue(
        session: AsyncSession,
        owner: LinkedOwner,
        analysis: AnalysisResult,
        source: SourceMessage,
        now: datetime,
    ) -> int:
        category = analysis_category(
            (analysis.score if source.manual_score is None else source.manual_score),
            source.source_type,
        )
        if not category_allowed(
            owner.settings,
            category,
            (analysis.score if source.manual_score is None else source.manual_score),
        ):
            return 0
        if category is NotificationCategory.IMPORTANT_MEETING:
            if source.source_timestamp <= now:
                return 0  # past meetings are not announced
            # A changed event gets a new analysis id (RC4 contract), an unchanged one does not.
            key = f"important_meeting:{source.id}:{analysis.id}"
        else:
            key = f"analysis:{analysis.id}"
        created = await enqueue(
            session,
            owner.organization_id,
            owner.owner_id,
            category,
            key,
            {
                "analysis_id": str(analysis.id),
                "source_id": str(source.id),
                "score": (analysis.score if source.manual_score is None else source.manual_score),
            },
            now,
        )
        return int(created is not None)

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


class EmailDeadlineNotificationSource:
    """Schedules 24h/2h reminders from validated analysis fields without another AI call."""

    offsets_minutes = (24 * 60, 2 * 60)

    def __init__(self, batch_size: int = 100) -> None:
        self.batch_size = batch_size

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        if not owner.settings.deadlines_enabled:
            return 0
        await self._cancel_stale(session, owner, now)
        handled = select(NotificationOutbox.id).where(
            NotificationOutbox.organization_id == owner.organization_id,
            NotificationOutbox.owner_id == owner.owner_id,
            NotificationOutbox.dedup_key.in_(
                tuple(
                    func.concat("deadline:", AnalysisResult.id, ":", offset)
                    for offset in self.offsets_minutes
                )
            ),
        )
        rows = (
            await session.execute(
                _owner_query(owner.organization_id, owner.owner_id)
                .where(
                    AnalysisResult.deadline_at > now,
                    AnalysisResult.deadline_at <= now + timedelta(hours=24),
                    SourceMessage.source_type.in_(EMAIL_SOURCE_TYPES),
                    ~handled.exists(),
                )
                .order_by(AnalysisResult.deadline_at, AnalysisResult.id)
                .limit(self.batch_size)
            )
        ).all()
        enqueued = 0
        for analysis, source in rows:
            assert analysis.deadline_at is not None
            for offset in self.offsets_minutes:
                created = await enqueue(
                    session,
                    owner.organization_id,
                    owner.owner_id,
                    NotificationCategory.EMAIL_DEADLINE,
                    f"deadline:{analysis.id}:{offset}",
                    {
                        "analysis_id": str(analysis.id),
                        "source_id": str(source.id),
                        "deadline_at": analysis.deadline_at.astimezone(UTC).isoformat(),
                        "offset_minutes": offset,
                    },
                    now,
                    next_attempt_at=max(now, analysis.deadline_at - timedelta(minutes=offset)),
                )
                enqueued += int(created is not None)
        await session.commit()
        return enqueued

    async def _cancel_stale(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> None:
        rows = list(
            (
                await session.scalars(
                    select(NotificationOutbox).where(
                        NotificationOutbox.organization_id == owner.organization_id,
                        NotificationOutbox.owner_id == owner.owner_id,
                        NotificationOutbox.category == NotificationCategory.EMAIL_DEADLINE.value,
                        NotificationOutbox.status.in_(_QUEUED),
                    )
                )
            ).all()
        )
        reader = EventReader(session)
        for row in rows:
            item = await reader.email_deadline(
                owner.organization_id, owner.owner_id, UUID(str(row.payload["analysis_id"]))
            )
            if (
                item is not None
                and item.deadline_at is not None
                and item.deadline_at > now
                and item.deadline_at.astimezone(UTC).isoformat() == row.payload.get("deadline_at")
            ):
                continue
            row.status = DeliveryStatus.CANCELLED.value
            row.last_error = DeliveryError.SOURCE_CHANGED.value
            row.updated_at = now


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


CALENDAR_HORIZON = timedelta(hours=72)


def meeting_payload(item: CalendarOccurrence) -> dict[str, object]:
    return {
        "event_id": str(item.event_id),
        "source_id": str(item.source_id) if item.source_id else "",
        "identity": item.identity,
        "version": item.version,
        "start_at": item.start_at.astimezone(UTC).isoformat(),
    }


async def _was_sent_for_other_version(
    session: AsyncSession, owner: LinkedOwner, category: NotificationCategory, prefix: str, key: str
) -> bool:
    found = (
        await session.execute(
            select(NotificationOutbox.id)
            .where(
                NotificationOutbox.organization_id == owner.organization_id,
                NotificationOutbox.owner_id == owner.owner_id,
                NotificationOutbox.category == category.value,
                NotificationOutbox.status == DeliveryStatus.SENT.value,
                NotificationOutbox.dedup_key.startswith(prefix, autoescape=True),
                NotificationOutbox.dedup_key != key,
            )
            .limit(1)
        )
    ).first()
    return found is not None


class CalendarNotificationSource:
    """Upcoming meetings, schedule conflicts and approaching deadlines from the RC4 calendar.

    Keys identify the occurrence and its version (start/end), so an unchanged event is never
    announced twice, recurring occurrences are separate, and a rescheduled event gets a fresh
    notification while the outdated queued one is cancelled by `reconcile`.
    """

    def __init__(self, feed: CalendarFeed, horizon: timedelta = CALENDAR_HORIZON) -> None:
        self.feed = feed
        self.horizon = horizon

    async def produce(self, session: AsyncSession, owner: LinkedOwner, now: datetime) -> int:
        settings = owner.settings
        snapshot = await self.feed.snapshot(
            session, owner.organization_id, owner.owner_id, now, now + self.horizon
        )
        if not snapshot.available:
            return 0
        lead = timedelta(minutes=settings.meeting_lead_minutes)
        planned: list[tuple[NotificationCategory, str, dict[str, object]]] = []
        if settings.meetings_enabled:
            for item in snapshot.active():
                if not item.all_day and item.start_at - lead <= now < item.start_at:
                    planned.append(
                        (
                            NotificationCategory.MEETING,
                            f"upcoming_meeting:{item.identity}:{item.version}",
                            meeting_payload(item),
                        )
                    )
            for first, second in snapshot.conflict_pairs():
                if max(first.end_at, second.end_at) <= now:
                    continue
                payload: dict[str, object] = {
                    "event_ids": [str(first.event_id), str(second.event_id)],
                    "versions": [first.version, second.version],
                }
                planned.append(
                    (
                        NotificationCategory.SCHEDULE_CONFLICT,
                        f"schedule_conflict:{first.event_id}:{second.event_id}:"
                        f"{first.version}:{second.version}",
                        payload,
                    )
                )
        if settings.deadlines_enabled:
            for item in snapshot.deadlines():
                if item.start_at > now:
                    planned.append(
                        (
                            NotificationCategory.DEADLINE,
                            f"deadline_approaching:{item.identity}:{item.version}",
                            meeting_payload(item),
                        )
                    )
        enqueued = 0
        for category, key, payload in planned:
            if category is not NotificationCategory.SCHEDULE_CONFLICT:
                prefix = key.rsplit(":", 1)[0] + ":"
                if await _was_sent_for_other_version(session, owner, category, prefix, key):
                    payload["rescheduled"] = True
            created = await enqueue(
                session, owner.organization_id, owner.owner_id, category, key, payload, now
            )
            enqueued += int(created is not None)
        await session.commit()
        return enqueued


async def reconcile_calendar_queue(
    session: AsyncSession,
    feed: CalendarFeed,
    owner: LinkedOwner,
    now: datetime,
) -> int:
    """Cancel queued calendar notifications whose occurrence changed, moved or was cancelled."""
    rows = (
        (
            await session.execute(
                select(NotificationOutbox).where(
                    NotificationOutbox.organization_id == owner.organization_id,
                    NotificationOutbox.owner_id == owner.owner_id,
                    NotificationOutbox.status.in_(_QUEUED),
                    NotificationOutbox.category.in_(
                        [category.value for category in CALENDAR_CATEGORIES]
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return 0
    snapshot = await calendar_window(session, feed, owner.organization_id, owner.owner_id, now)
    closed = 0
    for row in rows:
        reason = await calendar_notification_problem(session, feed, row, now, snapshot)
        if reason is None or reason is DeliveryError.SOURCE_UNAVAILABLE:
            continue  # still valid, or the calendar cannot be read right now: keep queued
        status = (
            DeliveryStatus.SKIPPED if reason is DeliveryError.EXPIRED else DeliveryStatus.CANCELLED
        )
        # Only rows still queued: a row claimed by the dispatcher is re-validated there.
        result = await session.execute(
            update(NotificationOutbox)
            .where(NotificationOutbox.id == row.id, NotificationOutbox.status.in_(_QUEUED))
            .values(status=status.value, last_error=reason.value, updated_at=now)
        )
        closed += result.rowcount or 0
    await session.commit()
    return closed


@dataclass(frozen=True)
class SentCalendarChange:
    notification_id: UUID
    telegram_message_id: int
    category: NotificationCategory
    cancelled: bool  # True: event cancelled/deleted; False: rescheduled


async def changed_sent_calendar_notifications(
    session: AsyncSession,
    feed: CalendarFeed,
    owner: LinkedOwner,
    now: datetime,
    sent_since: datetime,
) -> list[SentCalendarChange]:
    """Delivered reminders/deadlines for future events that were since moved or cancelled.

    Only messages delivered through the current link (`sent_since` = its `linked_at`) qualify:
    Telegram message IDs are per chat, so an older chat's ID must never be edited in a new one.
    """
    rows = (
        (
            await session.execute(
                select(NotificationOutbox).where(
                    NotificationOutbox.organization_id == owner.organization_id,
                    NotificationOutbox.owner_id == owner.owner_id,
                    NotificationOutbox.status == DeliveryStatus.SENT.value,
                    NotificationOutbox.category.in_(
                        [NotificationCategory.MEETING.value, NotificationCategory.DEADLINE.value]
                    ),
                    NotificationOutbox.telegram_message_id.is_not(None),
                    NotificationOutbox.sent_at >= max(now - CALENDAR_HORIZON, sent_since),
                    NotificationOutbox.payload["start_at"].astext.is_not(None),
                    NotificationOutbox.payload["outdated"].astext.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    rows = [row for row in rows if datetime.fromisoformat(row.payload["start_at"]) > now]
    if not rows:
        return []
    snapshot = await calendar_window(session, feed, owner.organization_id, owner.owner_id, now)
    if not snapshot.available:
        return []  # cannot tell; never claim a cancellation without data
    changes: list[SentCalendarChange] = []
    for row in rows:
        item = snapshot.get(UUID(str(row.payload["event_id"])))
        if (
            item is not None
            and item.status != "CANCELLED"
            and item.version == row.payload["version"]
        ):
            continue
        changes.append(
            SentCalendarChange(
                notification_id=row.id,
                telegram_message_id=int(row.telegram_message_id),
                category=NotificationCategory(row.category),
                cancelled=item is None or item.status == "CANCELLED",
            )
        )
    return changes


async def claim_outdated(session: AsyncSession, notification_id: UUID, now: datetime) -> bool:
    """Atomically reserve one edit of a delivered reminder (safe with several workers)."""
    claimed = (
        await session.execute(
            update(NotificationOutbox)
            .where(
                NotificationOutbox.id == notification_id,
                NotificationOutbox.payload["outdated"].astext.is_(None),
            )
            .values(
                payload=NotificationOutbox.payload.op("||")(
                    func.jsonb_build_object("outdated", "editing")
                ),
                updated_at=now,
            )
            .returning(NotificationOutbox.id)
        )
    ).first()
    await session.commit()
    return claimed is not None


async def mark_outdated(
    session: AsyncSession, notification_id: UUID, outcome: str | None, now: datetime
) -> None:
    """Record the edit outcome; `None` releases the reservation so the edit is retried."""
    payload = (
        NotificationOutbox.payload.op("-")("outdated")
        if outcome is None
        else NotificationOutbox.payload.op("||")(func.jsonb_build_object("outdated", outcome))
    )
    await session.execute(
        update(NotificationOutbox)
        .where(NotificationOutbox.id == notification_id)
        .values(payload=payload, updated_at=now)
    )
    await session.commit()


async def calendar_window(
    session: AsyncSession, feed: CalendarFeed, organization_id: UUID, owner_id: UUID, now: datetime
) -> CalendarSnapshot:
    """The window used to re-validate queued or delivered calendar notifications."""
    return await feed.snapshot(
        session,
        organization_id,
        owner_id,
        now - CALENDAR_HORIZON_PADDING,
        now + CALENDAR_HORIZON + CALENDAR_HORIZON_PADDING,
    )


async def calendar_notification_problem(
    session: AsyncSession,
    feed: CalendarFeed,
    row: NotificationOutbox,
    now: datetime,
    snapshot: CalendarSnapshot | None = None,
) -> DeliveryError | None:
    """None when the queued calendar notification is still accurate, else the reason."""
    category = NotificationCategory(row.category)
    payload = row.payload
    if category is NotificationCategory.IMPORTANT_MEETING:
        found = (
            await session.execute(
                select(SourceMessage.source_timestamp)
                .join(AnalysisResult, AnalysisResult.source_message_id == SourceMessage.id)
                .where(
                    AnalysisResult.id == UUID(str(payload["analysis_id"])),
                    AnalysisResult.organization_id == row.organization_id,
                    AnalysisResult.owner_id == row.owner_id,
                )
            )
        ).first()
        if found is None:
            return DeliveryError.SOURCE_CHANGED
        return DeliveryError.EXPIRED if found[0] <= now else None
    if snapshot is None:
        snapshot = await calendar_window(session, feed, row.organization_id, row.owner_id, now)
    if not snapshot.available:
        # Disconnected calendar: the reminder is void. Read failure: try again later.
        return (
            DeliveryError.SOURCE_UNAVAILABLE if snapshot.transient else DeliveryError.SOURCE_CHANGED
        )
    if category is NotificationCategory.SCHEDULE_CONFLICT:
        ids = [UUID(value) for value in payload.get("event_ids", [])]
        items = [snapshot.get(value) for value in ids]
        if len(items) != 2 or any(item is None or item.status == "CANCELLED" for item in items):
            return DeliveryError.SOURCE_CHANGED
        first, second = items
        if [first.version, second.version] != payload.get("versions") or (
            second.event_id not in first.conflict_event_ids
        ):
            return DeliveryError.SOURCE_CHANGED
        return DeliveryError.EXPIRED if max(first.end_at, second.end_at) <= now else None
    item = snapshot.get(UUID(str(payload["event_id"])))
    if item is None or item.status == "CANCELLED" or item.version != payload.get("version"):
        return DeliveryError.SOURCE_CHANGED
    if item.start_at <= now:
        return DeliveryError.EXPIRED
    if (
        category is NotificationCategory.DEADLINE
        and item.event_id not in snapshot.deadline_event_ids
    ):
        return DeliveryError.SOURCE_CHANGED
    return None


DIGEST_GRACE = timedelta(hours=3)


class DigestScheduler:
    """Enqueues at most one morning digest and one evening summary per owner per local day."""

    async def produce(
        self, session: AsyncSession, owner: LinkedOwner, now: datetime, *, allowed=None
    ) -> int:
        local = local_now(owner.settings.timezone, now)
        if owner.weekdays and local.weekday() not in owner.weekdays:
            return 0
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
            if allowed is not None and kind not in allowed:
                continue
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
