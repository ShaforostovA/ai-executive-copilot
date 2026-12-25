"""Notification worker: producers, digest scheduler and Telegram dispatcher.

Safe to run in several instances: producers rely on outbox dedup keys, the dispatcher leases
rows with `FOR UPDATE SKIP LOCKED`. Delivery is at-least-once (see TELEGRAM_NOTIFICATION_WORKER).
"""

import asyncio
import logging
import random
import time as monotonic_time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.infrastructure.database.models import User
from copilot_api.notifications.calendar_feed import (
    CALENDAR_HORIZON_PADDING,
    CalendarFeed,
    CalendarSnapshot,
    default_calendar_feed,
)
from copilot_api.notifications.categories import (
    CALENDAR_CATEGORIES,
    ContentMode,
    DeliveryError,
    DeliveryStatus,
    NotificationCategory,
)
from copilot_api.notifications.digest import DigestService
from copilot_api.notifications.outbox import SendGuard, claim_batch, finish, hold_for_send
from copilot_api.notifications.rendering import (
    RenderContext,
    render_conflict,
    render_deadline,
    render_digest,
    render_email_deadline,
    render_event,
    render_important_meeting,
    render_integration_problem,
    render_meeting_ready,
    render_outdated_calendar_notice,
    render_test,
    render_upcoming_meeting,
)
from copilot_api.notifications.settings_service import (
    NotificationSettingsService,
    category_allowed,
    deferral_until,
)
from copilot_api.notifications.sources import (
    CALENDAR_HORIZON,
    AnalysisNotificationSource,
    CalendarNotificationSource,
    DigestScheduler,
    EmailDeadlineNotificationSource,
    EventReader,
    IntegrationErrorSource,
    LinkedOwner,
    calendar_notification_problem,
    changed_sent_calendar_notifications,
    claim_outdated,
    linked_owners,
    mark_outdated,
    reconcile_calendar_queue,
)
from copilot_api.services.work_time import next_opening
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.models import NotificationOutbox
from copilot_api.telegram.settings import TelegramSettings
from copilot_api.telegram.transport import (
    TelegramBadRequest,
    TelegramConflict,
    TelegramError,
    TelegramForbidden,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramTransport,
)
from copilot_api.transcription.models import MeetingRecording

logger = logging.getLogger(__name__)
Clock = Callable[[], datetime]
# Categories that bypass quiet hours and mute: only the explicit user-initiated test.
_IMMEDIATE = {NotificationCategory.TEST}
# Categories rendered from a calendar snapshot (read once per delivery).
_SNAPSHOT_CATEGORIES = {
    NotificationCategory.MEETING,
    NotificationCategory.DEADLINE,
    NotificationCategory.SCHEDULE_CONFLICT,
}


def backoff_delay(
    attempts: int,
    base_seconds: float,
    max_seconds: float,
    jitter: Callable[[], float] = random.random,
) -> float:
    """Exponential backoff with ±10 % jitter; `attempts` counts the failed attempt just made."""
    raw = min(max_seconds, base_seconds * (2 ** max(0, attempts - 1)))
    return max(1.0, raw * (0.9 + 0.2 * jitter()))


class TelegramRateLimiter:
    """In-process limits: global messages/second and a minimum interval per chat."""

    def __init__(
        self,
        messages_per_second: float,
        per_chat_interval: float,
        monotonic: Callable[[], float] = monotonic_time.monotonic,
        sleep: Callable[[float], object] = asyncio.sleep,
    ) -> None:
        self.interval = 1.0 / messages_per_second
        self.per_chat_interval = per_chat_interval
        self.monotonic = monotonic
        self.sleep = sleep
        self._next_global = 0.0
        self._next_chat: dict[int, float] = {}
        self._paused_until = 0.0
        self._lock = asyncio.Lock()

    def pause(self, seconds: float) -> None:
        self._paused_until = max(self._paused_until, self.monotonic() + seconds)

    async def acquire(self, chat_id: int) -> None:
        async with self._lock:
            now = self.monotonic()
            ready = max(
                now, self._next_global, self._paused_until, self._next_chat.get(chat_id, 0.0)
            )
            self._next_global = ready + self.interval
            self._next_chat[chat_id] = ready + self.per_chat_interval
            if len(self._next_chat) > 10_000:
                self._next_chat = {
                    key: value for key, value in self._next_chat.items() if value > now
                }
        delay = ready - now
        if delay > 0:
            await self.sleep(delay)


class NotificationDispatcher:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        transport: TelegramTransport,
        settings: TelegramSettings,
        *,
        calendar: CalendarFeed | None = None,
        limiter: TelegramRateLimiter | None = None,
        clock: Clock = lambda: datetime.now(UTC),
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self.session_factory = session_factory
        self.transport = transport
        self.settings = settings
        self.calendar = calendar or default_calendar_feed()
        self.limiter = limiter or TelegramRateLimiter(
            settings.global_messages_per_second, settings.per_chat_interval_seconds
        )
        self.clock = clock
        self.jitter = jitter
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)

    async def run_once(self, notification_id: UUID | None = None) -> int:
        from copilot_api.core.config import Settings
        from copilot_api.services.control import SystemPolicy, admission, sample

        core = Settings()
        managed = core.deployment_profile != "legacy"
        async with self.session_factory() as session:
            if managed:
                enabled = (await session.get(SystemPolicy, 1)).config.get("enabled", [])
                if "notifications" not in enabled or admission(
                    core, sample(core), "notifications", enabled
                )[0] in ("BLOCKED", "WARNING"):
                    return 0
            rows = await claim_batch(
                session,
                limit=1 if managed else self.settings.dispatch_batch_size,
                lease=timedelta(seconds=self.settings.lease_seconds),
                now=self.clock(),
                notification_id=notification_id,
                max_attempts=self.settings.max_attempts,
            )
        if not managed:
            await asyncio.gather(*(self._guarded(row) for row in rows))
        else:
            for row in rows:
                await self._guarded(row)
        return len(rows)

    async def _guarded(self, row: NotificationOutbox) -> None:
        async with self._semaphore:
            try:
                await self.deliver(row)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the worker must survive one bad row
                logger.error("Notification delivery crashed: %s", type(error).__name__)
                await self._retry_or_fail(
                    row, DeliveryError.UNKNOWN, self.settings.retry_max_seconds
                )

    async def _finish(self, row: NotificationOutbox, status: DeliveryStatus, **kwargs) -> None:
        async with self.session_factory() as session:
            await finish(
                session, row.id, status, now=self.clock(), lease_until=row.lease_until, **kwargs
            )

    async def _calendar_snapshot(
        self, session: AsyncSession, row: NotificationOutbox, now: datetime
    ) -> CalendarSnapshot:
        return await self.calendar.snapshot(
            session,
            row.organization_id,
            row.owner_id,
            now - CALENDAR_HORIZON_PADDING,
            now + CALENDAR_HORIZON + CALENDAR_HORIZON_PADDING,
        )

    async def deliver(self, row: NotificationOutbox) -> None:
        from fastapi import HTTPException

        from copilot_api.core.config import Settings
        from copilot_api.services.control import permit

        category = NotificationCategory(row.category)
        module = {
            NotificationCategory.MORNING_DIGEST: "morning",
            NotificationCategory.EVENING_SUMMARY: "evening",
        }.get(category, "notifications")
        try:
            async with permit(self.session_factory, Settings(), row.owner_id, module):
                await self._deliver_allowed(row)
        except HTTPException as error:
            if error.status_code == 403:
                await self._finish(
                    row, DeliveryStatus.SKIPPED, error=DeliveryError.DISABLED_BY_SETTINGS
                )
            else:
                await self._finish(
                    row,
                    DeliveryStatus.DEFERRED,
                    next_attempt_at=self.clock() + timedelta(minutes=2),
                )

    async def _deliver_allowed(self, row):
        now = self.clock()
        category = NotificationCategory(row.category)
        async with self.session_factory() as session:
            link = await TelegramLinkService(session).active_link_for_owner(
                row.organization_id, row.owner_id
            )
            if link is None:
                await self._finish(row, DeliveryStatus.CANCELLED, error=DeliveryError.NOT_LINKED)
                return
            link_id, chat_id = link.id, link.chat_id
            settings = await NotificationSettingsService(session).get(
                row.organization_id, row.owner_id
            )
            score = row.payload.get("score")
            if not category_allowed(settings, category, score if isinstance(score, int) else None):
                await self._finish(
                    row, DeliveryStatus.SKIPPED, error=DeliveryError.DISABLED_BY_SETTINGS
                )
                return
            snapshot = None
            if category in _SNAPSHOT_CATEGORIES:
                snapshot = await self._calendar_snapshot(session, row, now)
            if category in CALENDAR_CATEGORIES:
                problem = await calendar_notification_problem(
                    session, self.calendar, row, now, snapshot
                )
                if problem is DeliveryError.SOURCE_UNAVAILABLE:
                    await self._retry_or_fail(row, problem, self._backoff(row.attempts + 1))
                    return
                if problem is not None:
                    status = (
                        DeliveryStatus.SKIPPED
                        if problem is DeliveryError.EXPIRED
                        else DeliveryStatus.CANCELLED
                    )
                    await self._finish(row, status, error=problem)
                    return
            if category not in _IMMEDIATE:
                until = deferral_until(settings, now)
                # Explicit digest times and time-critical reminders retain their own schedules.
                if category in {
                    NotificationCategory.IMPORTANT_EVENT,
                    NotificationCategory.MEETING_READY,
                    NotificationCategory.INTEGRATION_ERROR,
                }:
                    prefs = await session.scalar(
                        select(User.preferences).where(
                            User.id == row.owner_id, User.organization_id == row.organization_id
                        )
                    )
                    until = next_opening(prefs or {}, until or now) or until
                if until is not None:
                    await self._finish(row, DeliveryStatus.DEFERRED, next_attempt_at=until)
                    return
            context = RenderContext(
                content_mode=ContentMode(settings.content_mode),
                timezone=settings.timezone,
                web_url=self.settings.web_url(""),
            )
            text = await self._render(session, row, category, context, snapshot)
            if text is None:
                # Source data disappeared or the problem was resolved before delivery.
                await self._finish(row, DeliveryStatus.SKIPPED)
                return
        await self.limiter.acquire(chat_id)
        failure: TelegramError | None = None
        sent = None
        async with self.session_factory() as session, session.begin():
            guard = await hold_for_send(session, row.id, row.lease_until, link_id, chat_id)
            if guard is SendGuard.OK:
                try:
                    sent = await self.transport.send_message(chat_id, text)
                except TelegramError as error:
                    failure = error
        if guard is SendGuard.LEASE_LOST:
            return  # another worker took the row over after our lease expired
        if guard is SendGuard.LINK_CHANGED:
            await self._finish(row, DeliveryStatus.CANCELLED, error=DeliveryError.NOT_LINKED)
            return
        if failure is None:
            await self._finish(
                row, DeliveryStatus.SENT, attempted=True, telegram_message_id=sent.message_id
            )
            return
        await self._handle_send_failure(row, failure, link_id)

    async def _handle_send_failure(
        self, row: NotificationOutbox, error: TelegramError, link_id: UUID
    ) -> None:
        if isinstance(error, TelegramRetryAfter):
            self.limiter.pause(error.retry_after)
            # Telegram did not accept the message: do not count towards max attempts.
            await self._finish(
                row,
                DeliveryStatus.RETRY,
                error=DeliveryError.RATE_LIMITED,
                next_attempt_at=self.clock() + timedelta(seconds=error.retry_after),
            )
        elif isinstance(error, TelegramForbidden):
            async with self.session_factory() as session:
                # Only the link that was used; a newer relink by the owner stays intact.
                await TelegramLinkService(session).revoke_link(
                    link_id, reason="blocked", now=self.clock()
                )
            await self._finish(
                row, DeliveryStatus.FAILED, attempted=True, error=DeliveryError.FORBIDDEN
            )
        elif isinstance(error, (TelegramBadRequest, TelegramConflict)):
            await self._finish(
                row, DeliveryStatus.FAILED, attempted=True, error=DeliveryError.BAD_REQUEST
            )
        elif isinstance(error, TelegramNetworkError):
            if error.ambiguous and not self.settings.retry_ambiguous:
                await self._finish(
                    row, DeliveryStatus.FAILED, attempted=True, error=DeliveryError.NETWORK
                )
                return
            delay = (
                self.settings.ambiguous_retry_seconds
                if error.ambiguous
                else self._backoff(row.attempts + 1)
            )
            await self._retry_or_fail(row, DeliveryError.NETWORK, delay)
        else:
            await self._retry_or_fail(
                row, DeliveryError.TELEGRAM_UNAVAILABLE, self._backoff(row.attempts + 1)
            )

    async def update_outdated_calendar_messages(
        self, session: AsyncSession, owner: LinkedOwner, now: datetime
    ) -> int:
        """Edit delivered reminders whose event was moved or cancelled (no extra messages)."""
        link = await TelegramLinkService(session).active_link_for_owner(
            owner.organization_id, owner.owner_id
        )
        if link is None or link.linked_at is None:
            return 0
        changes = await changed_sent_calendar_notifications(
            session, self.calendar, owner, now, link.linked_at
        )
        if not changes:
            return 0
        context = RenderContext(
            content_mode=ContentMode(owner.settings.content_mode),
            timezone=owner.settings.timezone,
            web_url=self.settings.web_url(""),
        )
        edited = 0
        for change in changes:
            if not await claim_outdated(session, change.notification_id, now):
                continue  # another worker is editing it
            outcome: str | None = "cancelled" if change.cancelled else "rescheduled"
            await self.limiter.acquire(link.chat_id)
            try:
                await self.transport.edit_message_text(
                    link.chat_id,
                    change.telegram_message_id,
                    render_outdated_calendar_notice(change.cancelled, context),
                )
            except TelegramBadRequest:
                outcome = f"{outcome}:not_editable"  # message deleted by the user or too old
            except TelegramRetryAfter as error:
                self.limiter.pause(error.retry_after)
                await mark_outdated(session, change.notification_id, None, now)
                break
            except TelegramError:
                outcome = None  # release the reservation, try again on the next cycle
            else:
                edited += 1
            await mark_outdated(session, change.notification_id, outcome, now)
        return edited

    def _backoff(self, attempts: int) -> float:
        return backoff_delay(
            attempts, self.settings.retry_base_seconds, self.settings.retry_max_seconds, self.jitter
        )

    async def _retry_or_fail(
        self, row: NotificationOutbox, error: DeliveryError, delay: float
    ) -> None:
        if row.attempts + 1 >= self.settings.max_attempts:
            await self._finish(row, DeliveryStatus.FAILED, attempted=True, error=error)
            return
        await self._finish(
            row,
            DeliveryStatus.RETRY,
            attempted=True,
            error=error,
            next_attempt_at=self.clock() + timedelta(seconds=delay),
        )

    async def _render(
        self,
        session: AsyncSession,
        row: NotificationOutbox,
        category: NotificationCategory,
        context: RenderContext,
        snapshot: CalendarSnapshot | None = None,
    ) -> str | None:
        payload = row.payload
        if category is NotificationCategory.TEST:
            return render_test(context)
        if category in (NotificationCategory.URGENT_EMAIL, NotificationCategory.IMPORTANT_EVENT):
            item = await EventReader(session).item(
                row.organization_id, row.owner_id, UUID(str(payload["analysis_id"]))
            )
            return render_event(category, item, context) if item else None
        if category is NotificationCategory.EMAIL_DEADLINE:
            item = await EventReader(session).email_deadline(
                row.organization_id, row.owner_id, UUID(str(payload["analysis_id"]))
            )
            if (
                item is None
                or item.deadline_at is None
                or item.deadline_at <= self.clock()
                or item.deadline_at.astimezone(UTC).isoformat() != payload.get("deadline_at")
            ):
                return None
            return render_email_deadline(item, int(payload["offset_minutes"]), context)
        if category is NotificationCategory.INTEGRATION_ERROR:
            problems = await EventReader(session).integration_problems(
                row.organization_id, row.owner_id
            )
            problem = next(
                (p for p in problems if str(p.connection_id) == payload.get("connection_id")), None
            )
            if problem is None:
                return None  # resolved before delivery
            return render_integration_problem(problem, problem.status, problem.provider, context)
        if category is NotificationCategory.IMPORTANT_MEETING:
            item = await EventReader(session).item(
                row.organization_id, row.owner_id, UUID(str(payload["analysis_id"]))
            )
            return render_important_meeting(item, context) if item else None
        if category is NotificationCategory.MEETING_READY:
            recording = await session.scalar(
                select(MeetingRecording).where(
                    MeetingRecording.id == UUID(str(payload["recording_id"])),
                    MeetingRecording.organization_id == row.organization_id,
                    MeetingRecording.owner_id == row.owner_id,
                    MeetingRecording.status == "READY",
                )
            )
            return (
                render_meeting_ready(recording.id, recording.title, context)
                if recording is not None
                else None
            )
        if category in (
            NotificationCategory.MEETING,
            NotificationCategory.DEADLINE,
            NotificationCategory.SCHEDULE_CONFLICT,
        ):
            now = self.clock()
            if snapshot is None:
                snapshot = await self._calendar_snapshot(session, row, now)
            if category is NotificationCategory.SCHEDULE_CONFLICT:
                first, second = (snapshot.get(UUID(value)) for value in payload["event_ids"])
                return render_conflict(first, second, context) if first and second else None
            item = snapshot.get(UUID(str(payload["event_id"])))
            if item is None:
                return None
            rescheduled = bool(payload.get("rescheduled"))
            if category is NotificationCategory.MEETING:
                return render_upcoming_meeting(item, context, now, rescheduled)
            return render_deadline(item, context, rescheduled)
        if category in (NotificationCategory.MORNING_DIGEST, NotificationCategory.EVENING_SUMMARY):
            settings = await NotificationSettingsService(session).get(
                row.organization_id, row.owner_id
            )
            data = await DigestService(session, self.calendar).build(
                row.organization_id, row.owner_id, settings, str(payload.get("kind")), self.clock()
            )
            return render_digest(data, context)
        return None


class NotificationWorker:
    """Periodic producer + digest scheduler + dispatcher loop for `telegram-service`."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        dispatcher: NotificationDispatcher,
        settings: TelegramSettings,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self.session_factory = session_factory
        self.dispatcher = dispatcher
        self.settings = settings
        self.clock = clock
        self.analysis_source = AnalysisNotificationSource(settings.producer_batch_size)
        self.email_deadline_source = EmailDeadlineNotificationSource(settings.producer_batch_size)
        self.calendar_source = CalendarNotificationSource(dispatcher.calendar)
        self.integration_source = IntegrationErrorSource()
        self.digest_scheduler = DigestScheduler()

    async def produce(self) -> int:
        now = self.clock()
        async with self.session_factory() as session:
            await TelegramLinkService(session).expire_stale_pending(now)
            owners = await linked_owners(session)
        produced = 0
        for owner in owners:
            # One owner's broken data or calendar must not stop notifications for everyone else.
            try:
                produced += await self._produce_for(owner, now)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - log the type only, never the data
                logger.error("Notification producer failed for one owner: %s", type(error).__name__)
        return produced

    async def _produce_for(self, owner: LinkedOwner, now: datetime) -> int:
        from fastapi import HTTPException

        from copilot_api.core.config import Settings
        from copilot_api.services.control import permit

        try:
            async with permit(
                self.session_factory, Settings(), owner.owner_id, "notifications"
            ) as allowed:
                return await self._produce_allowed(owner, now, allowed)
        except HTTPException:
            return 0

    async def _produce_allowed(self, owner, now, allowed):
        produced = 0
        async with self.session_factory() as session:
            produced += await self.analysis_source.produce(session, owner, now)
            produced += await self.email_deadline_source.produce(session, owner, now)
            produced += await self.integration_source.produce(session, owner, now)
            if allowed is None:
                produced += await self.digest_scheduler.produce(session, owner, now)
            else:
                produced += await self.digest_scheduler.produce(
                    session, owner, now, allowed=allowed
                )
            produced += await self.calendar_source.produce(session, owner, now)
            await reconcile_calendar_queue(session, self.dispatcher.calendar, owner, now)
            await self.dispatcher.update_outdated_calendar_messages(session, owner, now)
        return produced

    async def run_cycle(self) -> tuple[int, int]:
        produced = await self.produce()
        sent = await self.dispatcher.run_once()
        return produced, sent

    async def run_forever(self) -> None:
        while True:
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - keep the loop alive, log type only
                logger.error("Notification worker cycle failed: %s", type(error).__name__)
            await asyncio.sleep(self.settings.worker_interval_seconds)
