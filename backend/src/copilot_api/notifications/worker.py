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

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.notifications.calendar_feed import (
    CALENDAR_HORIZON_PADDING,
    CalendarFeed,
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
from copilot_api.notifications.outbox import claim_batch, finish
from copilot_api.notifications.rendering import (
    RenderContext,
    render_conflict,
    render_deadline,
    render_digest,
    render_event,
    render_important_meeting,
    render_integration_problem,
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
    EventReader,
    IntegrationErrorSource,
    LinkedOwner,
    calendar_notification_problem,
    changed_sent_calendar_notifications,
    linked_owners,
    mark_outdated,
    reconcile_calendar_queue,
)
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
    TelegramServerError,
    TelegramTransport,
)

logger = logging.getLogger(__name__)
Clock = Callable[[], datetime]
# Categories that bypass quiet hours and mute: only the explicit user-initiated test.
_IMMEDIATE = {NotificationCategory.TEST}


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
        async with self.session_factory() as session:
            rows = await claim_batch(
                session,
                limit=self.settings.dispatch_batch_size,
                lease=timedelta(seconds=self.settings.lease_seconds),
                now=self.clock(),
                notification_id=notification_id,
            )
        await asyncio.gather(*(self._guarded(row) for row in rows))
        return len(rows)

    async def _guarded(self, row: NotificationOutbox) -> None:
        async with self._semaphore:
            try:
                await self.deliver(row)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the worker must survive one bad row
                logger.error("Notification delivery crashed: %s", type(error).__name__)
                await self._finish(
                    row.id,
                    DeliveryStatus.RETRY,
                    attempted=True,
                    next_attempt_at=self.clock()
                    + timedelta(seconds=self.settings.retry_max_seconds),
                    error=DeliveryError.UNKNOWN,
                )

    async def _finish(self, notification_id: UUID, status: DeliveryStatus, **kwargs) -> None:
        async with self.session_factory() as session:
            await finish(session, notification_id, status, now=self.clock(), **kwargs)

    async def deliver(self, row: NotificationOutbox) -> None:
        now = self.clock()
        category = NotificationCategory(row.category)
        async with self.session_factory() as session:
            link = await TelegramLinkService(session).active_link_for_owner(
                row.organization_id, row.owner_id
            )
            if link is None:
                await finish(
                    session,
                    row.id,
                    DeliveryStatus.CANCELLED,
                    now=now,
                    error=DeliveryError.NOT_LINKED,
                )
                return
            settings = await NotificationSettingsService(session).get(
                row.organization_id, row.owner_id
            )
            score = row.payload.get("score")
            if not category_allowed(settings, category, score if isinstance(score, int) else None):
                await finish(
                    session,
                    row.id,
                    DeliveryStatus.SKIPPED,
                    now=now,
                    error=DeliveryError.DISABLED_BY_SETTINGS,
                )
                return
            if category in CALENDAR_CATEGORIES:
                problem = await calendar_notification_problem(session, self.calendar, row, now)
                if problem is not None:
                    status = (
                        DeliveryStatus.SKIPPED
                        if problem is DeliveryError.EXPIRED
                        else DeliveryStatus.CANCELLED
                    )
                    await finish(session, row.id, status, now=now, error=problem)
                    return
            if category not in _IMMEDIATE:
                until = deferral_until(settings, now)
                if until is not None:
                    await finish(
                        session, row.id, DeliveryStatus.DEFERRED, now=now, next_attempt_at=until
                    )
                    return
            context = RenderContext(
                content_mode=ContentMode(settings.content_mode),
                timezone=settings.timezone,
                web_url=self.settings.web_url(""),
            )
            text = await self._render(session, row, category, context, settings)
            chat_id = link.chat_id
            if text is None:
                # Source data disappeared or the problem was resolved before delivery.
                await finish(session, row.id, DeliveryStatus.SKIPPED, now=now)
                return
        await self.limiter.acquire(chat_id)
        try:
            sent = await self.transport.send_message(chat_id, text)
        except TelegramRetryAfter as error:
            self.limiter.pause(error.retry_after)
            # Telegram did not accept the message: do not count towards max attempts.
            await self._finish(
                row.id,
                DeliveryStatus.RETRY,
                error=DeliveryError.RATE_LIMITED,
                next_attempt_at=self.clock() + timedelta(seconds=error.retry_after),
            )
        except TelegramForbidden:
            async with self.session_factory() as session:
                await TelegramLinkService(session).unlink(
                    row.organization_id, row.owner_id, reason="blocked"
                )
            await self._finish(
                row.id, DeliveryStatus.FAILED, attempted=True, error=DeliveryError.FORBIDDEN
            )
        except (TelegramBadRequest, TelegramConflict):
            await self._finish(
                row.id, DeliveryStatus.FAILED, attempted=True, error=DeliveryError.BAD_REQUEST
            )
        except TelegramNetworkError as error:
            delay = (
                self.settings.ambiguous_retry_seconds
                if error.ambiguous
                else self._backoff(row.attempts + 1)
            )
            await self._retry_or_fail(row, DeliveryError.NETWORK, delay)
        except (TelegramServerError, TelegramError):
            await self._retry_or_fail(
                row, DeliveryError.TELEGRAM_UNAVAILABLE, self._backoff(row.attempts + 1)
            )
        else:
            await self._finish(
                row.id, DeliveryStatus.SENT, attempted=True, telegram_message_id=sent.message_id
            )

    async def update_outdated_calendar_messages(
        self, session: AsyncSession, owner: LinkedOwner, now: datetime
    ) -> int:
        """Edit delivered reminders whose event was moved or cancelled (no extra messages)."""
        changes = await changed_sent_calendar_notifications(session, self.calendar, owner, now)
        if not changes:
            return 0
        link = await TelegramLinkService(session).active_link_for_owner(
            owner.organization_id, owner.owner_id
        )
        if link is None:
            return 0
        context = RenderContext(
            content_mode=ContentMode(owner.settings.content_mode),
            timezone=owner.settings.timezone,
            web_url=self.settings.web_url(""),
        )
        edited = 0
        for change in changes:
            outcome = "cancelled" if change.cancelled else "rescheduled"
            await self.limiter.acquire(link.chat_id)
            try:
                await self.transport.edit_message_text(
                    link.chat_id,
                    change.telegram_message_id,
                    render_outdated_calendar_notice(change.cancelled, context),
                )
            except TelegramBadRequest:
                outcome += ":not_editable"  # message deleted by the user or too old
            except TelegramRetryAfter as error:
                self.limiter.pause(error.retry_after)
                break
            except TelegramError:
                continue  # try again on the next cycle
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
            await self._finish(row.id, DeliveryStatus.FAILED, attempted=True, error=error)
            return
        await self._finish(
            row.id,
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
        settings,
    ) -> str | None:
        payload = row.payload
        if category is NotificationCategory.TEST:
            return render_test(context)
        if category in (NotificationCategory.URGENT_EMAIL, NotificationCategory.IMPORTANT_EVENT):
            item = await EventReader(session).item(
                row.organization_id, row.owner_id, UUID(str(payload["analysis_id"]))
            )
            return render_event(category, item, context) if item else None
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
        if category in (
            NotificationCategory.MEETING,
            NotificationCategory.DEADLINE,
            NotificationCategory.SCHEDULE_CONFLICT,
        ):
            now = self.clock()
            snapshot = await self.calendar.snapshot(
                session,
                row.organization_id,
                row.owner_id,
                now - CALENDAR_HORIZON_PADDING,
                now + CALENDAR_HORIZON + CALENDAR_HORIZON_PADDING,
            )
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
            async with self.session_factory() as session:
                produced += await self.analysis_source.produce(session, owner, now)
                produced += await self.integration_source.produce(session, owner, now)
                produced += await self.digest_scheduler.produce(session, owner, now)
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
