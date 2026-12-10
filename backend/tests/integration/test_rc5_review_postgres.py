# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""Regression tests for defects found in the RC5 security/correctness review (stage 8).

Each test names the defect it guards against; see docs/RC5_REVIEW.md.
"""

from datetime import UTC, datetime, timedelta

import pytest
from rc5_calendar_fixtures import calendar_event, calendar_response
from rc5_support import (  # noqa: F401
    add_analysis,
    create_owner,
    database_url,
    rc5_migrated,
    session_factory,
)
from sqlalchemy import update
from test_rc5_calendar_postgres import calendar_stack, rows, save_settings
from test_rc5_outbox_postgres import CHAT, TELEGRAM, Clock, link_owner, outbox_rows, stack

from copilot_api.notifications.calendar_feed import FixtureCalendarFeed, unavailable
from copilot_api.notifications.categories import NotificationCategory
from copilot_api.notifications.outbox import claim_batch, enqueue
from copilot_api.notifications.settings_service import NotificationSettingsService
from copilot_api.notifications.sources import (
    AnalysisNotificationSource,
    claim_outdated,
    linked_owners,
)
from copilot_api.notifications.worker import NotificationDispatcher, TelegramRateLimiter
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.models import NotificationOutbox, TelegramLink
from copilot_api.telegram.transport import MockTelegramTransport, TelegramForbidden

pytestmark = pytest.mark.asyncio


class HookLimiter(TelegramRateLimiter):
    """Runs `hook` while the dispatcher waits for its rate-limit slot."""

    def __init__(self, hook) -> None:
        super().__init__(1000, 0)
        self.hook = hook

    async def acquire(self, chat_id: int) -> None:
        await self.hook()


def hooked_dispatcher(factory, hook, transport=None, clock=None):
    return NotificationDispatcher(
        factory,
        transport or MockTelegramTransport(),
        TELEGRAM,
        clock=clock or Clock(),
        jitter=lambda: 0.5,
        limiter=HookLimiter(hook),
    )


async def queue_test(factory, owner, key="test:1", now=None) -> None:
    async with factory() as session:
        await enqueue(
            session,
            owner.organization_id,
            owner.user_id,
            NotificationCategory.TEST,
            key,
            {},
            now or datetime.now(UTC),
        )
        await session.commit()


async def active_link(factory, owner) -> TelegramLink:
    async with factory() as session:
        return await TelegramLinkService(session).active_link_for_owner(
            owner.organization_id, owner.user_id
        )


# --- R1: watermark stalled by a burst of already handled analyses ---------------------------


async def test_watermark_is_not_stalled_by_burst_behind_it(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    source = AnalysisNotificationSource(batch_size=5)
    async with session_factory() as session:
        (linked,) = await linked_owners(session)
    base = linked.watermark_at
    # A burst of 7 analyses committed just behind the watermark (inside the lookback window).
    for _ in range(7):
        await add_analysis(session_factory, owner, score=70, created_at=base + timedelta(0))
    now = base + timedelta(seconds=30)
    for _ in range(3):
        async with session_factory() as session:
            (linked,) = await linked_owners(session)
            await source.produce(session, linked, now)
    assert len(await outbox_rows(session_factory)) == 7  # late rows, each enqueued once
    # New analysis after the watermark: the old code never reached it (batch full of old rows).
    _, fresh = await add_analysis(
        session_factory, owner, score=70, created_at=base + timedelta(seconds=10)
    )
    async with session_factory() as session:
        (linked,) = await linked_owners(session)
        assert await source.produce(session, linked, now) == 1
    keys = {row.dedup_key for row in await outbox_rows(session_factory)}
    assert f"analysis:{fresh}" in keys and len(keys) == 8
    async with session_factory() as session:
        (linked,) = await linked_owners(session)
    assert (linked.watermark_at, linked.watermark_id) == (base + timedelta(seconds=10), fresh)


# --- R2: message sent after unlink / relink while waiting for the rate limiter --------------


async def test_unlink_while_waiting_for_rate_limit_sends_nothing(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await queue_test(session_factory, owner)

    async def unlink() -> None:
        async with session_factory() as session:
            await TelegramLinkService(session).unlink(owner.organization_id, owner.user_id)

    transport = MockTelegramTransport()
    dispatcher = hooked_dispatcher(session_factory, unlink, transport)
    assert await dispatcher.run_once() == 1
    assert transport.sent == []
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.last_error) == ("CANCELLED", "not_linked")


async def test_relink_to_other_telegram_while_waiting_sends_nothing(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner, chat=CHAT)
    await queue_test(session_factory, owner)

    async def relink() -> None:
        await link_owner(session_factory, owner, chat=CHAT + 500)

    transport = MockTelegramTransport()
    await hooked_dispatcher(session_factory, relink, transport).run_once()
    assert all(message.chat_id != CHAT for message in transport.sent)
    [row] = await outbox_rows(session_factory)
    assert row.status == "CANCELLED"


# --- R3: duplicate after the lease expired during a long wait -------------------------------


async def test_lease_taken_over_during_wait_is_left_to_new_holder(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await queue_test(session_factory, owner)
    other_lease = datetime.now(UTC) + timedelta(minutes=5)

    async def taken_over() -> None:
        async with session_factory() as session:
            await session.execute(update(NotificationOutbox).values(lease_until=other_lease))
            await session.commit()

    transport = MockTelegramTransport()
    await hooked_dispatcher(session_factory, taken_over, transport).run_once()
    assert transport.sent == []
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.lease_until) == ("SENDING", other_lease)  # untouched


# --- R4: 403 from an old chat revoked the owner's newer link ---------------------------------


async def test_blocked_old_chat_does_not_revoke_new_link(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner, chat=CHAT)
    old = await active_link(session_factory, owner)
    await link_owner(session_factory, owner, chat=CHAT + 1)
    await queue_test(session_factory, owner, "test:new")
    async with session_factory() as session:
        assert await TelegramLinkService(session).revoke_link(old.id, reason="blocked") is False
    new = await active_link(session_factory, owner)
    assert new is not None and new.chat_id == CHAT + 1
    [row] = await outbox_rows(session_factory)
    assert row.status == "PENDING"

    transport = MockTelegramTransport()
    transport.failures = [TelegramForbidden("blocked")]
    worker, _, _ = stack(session_factory, transport)
    await worker.dispatcher.run_once()
    assert (await active_link(session_factory, owner)) is None  # the link actually used


# --- R5: a row that crashes workers looped forever --------------------------------------------


async def test_expired_lease_counts_as_attempt_and_fails_after_max(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    clock = Clock()
    await queue_test(session_factory, owner, now=clock.now)
    for _ in range(TELEGRAM.max_attempts):  # first claim + (max - 1) reclaims after crashes
        async with session_factory() as session:
            claimed = await claim_batch(
                session,
                limit=5,
                lease=timedelta(seconds=60),
                now=clock.now,
                max_attempts=TELEGRAM.max_attempts,
            )
        assert len(claimed) == 1  # simulated crash while SENDING
        clock.advance(seconds=61)
    async with session_factory() as session:
        claimed = await claim_batch(
            session,
            limit=5,
            lease=timedelta(seconds=60),
            now=clock.now,
            max_attempts=TELEGRAM.max_attempts,
        )
    assert claimed == []
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.last_error, row.attempts) == (
        "FAILED",
        "unknown",
        TELEGRAM.max_attempts,
    )


async def test_render_crash_is_retried_then_failed(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    clock = Clock()
    async with session_factory() as session:
        await enqueue(
            session,
            owner.organization_id,
            owner.user_id,
            NotificationCategory.URGENT_EMAIL,
            "analysis:broken",
            {"analysis_id": "not-a-uuid", "score": 90},
            clock.now,
        )
        await session.commit()
    worker, transport, _ = stack(session_factory, clock=clock)
    for _ in range(TELEGRAM.max_attempts):
        await worker.dispatcher.run_once()
        clock.advance(seconds=TELEGRAM.retry_max_seconds + 1)
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.last_error) == ("FAILED", "unknown") and transport.sent == []


# --- R6: one owner's failure stopped producers for every owner ---------------------------------


class ExplodingFeed(FixtureCalendarFeed):
    def __init__(self, broken_owner) -> None:
        super().__init__()
        self.broken_owner = broken_owner

    async def snapshot(self, session, organization_id, owner_id, start, end):
        if owner_id == self.broken_owner:
            raise RuntimeError("synthetic calendar failure")
        return await super().snapshot(session, organization_id, owner_id, start, end)


async def test_producer_failure_is_isolated_per_owner(session_factory) -> None:
    broken = await create_owner(session_factory, email="broken@example.test")
    healthy = await create_owner(session_factory, email="healthy@example.test")
    await link_owner(session_factory, broken, chat=CHAT)
    await link_owner(session_factory, healthy, chat=CHAT + 1)
    feed = ExplodingFeed(broken.user_id)
    worker, transport, clock = calendar_stack(session_factory, feed)
    feed.set(
        healthy.organization_id,
        healthy.user_id,
        calendar_response(calendar_event(clock.now + timedelta(minutes=10))),
    )
    for owner in (broken, healthy):
        await save_settings(session_factory, owner)
    await worker.run_cycle()
    assert [message.chat_id for message in transport.sent] == [CHAT + 1]


# --- R7: a transient calendar read error cancelled valid reminders -----------------------------


class SwitchableFeed(FixtureCalendarFeed):
    down = False

    async def snapshot(self, session, organization_id, owner_id, start, end):
        if self.down:
            return unavailable("Календарь временно недоступен.", transient=True)
        return await super().snapshot(session, organization_id, owner_id, start, end)


async def test_transient_calendar_outage_retries_instead_of_cancelling(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await save_settings(session_factory, owner)
    feed = SwitchableFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(calendar_event(clock.now + timedelta(minutes=12))),
    )
    assert await worker.produce() == 1
    feed.down = True
    await worker.run_cycle()
    (row,) = await rows(session_factory, "MEETING")
    assert (row.status, row.last_error) == ("RETRY", "source_unavailable")
    feed.down = False
    clock.advance(minutes=2)
    await worker.run_cycle()
    (row,) = await rows(session_factory, "MEETING")
    assert row.status == "SENT" and len(transport.sent) == 1


async def test_disconnected_calendar_cancels_queued_reminder(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await save_settings(session_factory, owner)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    feed.set(
        owner.organization_id,
        owner.user_id,
        calendar_response(calendar_event(clock.now + timedelta(minutes=12))),
    )
    await worker.produce()
    feed.payloads.clear()  # calendar disconnected by the owner
    await worker.run_cycle()
    (row,) = await rows(session_factory, "MEETING")
    assert (row.status, row.last_error) == ("CANCELLED", "source_changed")
    assert transport.sent == []


# --- R8: edit of a delivered reminder in the wrong chat / by two workers -----------------------


async def test_outdated_edit_skips_messages_of_previous_link(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner, chat=CHAT)
    await save_settings(session_factory, owner)
    feed = FixtureCalendarFeed()
    worker, transport, clock = calendar_stack(session_factory, feed)
    event = calendar_event(clock.now + timedelta(minutes=10))
    feed.set(owner.organization_id, owner.user_id, calendar_response(event))
    await worker.run_cycle()
    assert len(transport.sent) == 1
    await link_owner(session_factory, owner, chat=CHAT + 7)  # new Telegram account
    clock.advance(seconds=1)
    feed.set(owner.organization_id, owner.user_id, calendar_response())  # event cancelled
    await worker.run_cycle()
    assert transport.edited == []  # message ID of the old chat is never used in the new chat


async def test_outdated_edit_is_claimed_once(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await queue_test(session_factory, owner)
    [row] = await outbox_rows(session_factory)
    async with session_factory() as session:
        first = await claim_outdated(session, row.id, datetime.now(UTC))
    async with session_factory() as session:
        second = await claim_outdated(session, row.id, datetime.now(UTC))
    assert (first, second) == (True, False)


# --- Tenant isolation of the shared queue --------------------------------------------------------


async def test_shared_queue_never_crosses_organizations(session_factory) -> None:
    alpha = await create_owner(session_factory, email="alpha@example.test")
    beta = await create_owner(session_factory, email="beta@example.test")
    assert alpha.organization_id != beta.organization_id
    await link_owner(session_factory, alpha, chat=CHAT)
    await link_owner(session_factory, beta, chat=CHAT + 1)
    for owner in (alpha, beta):
        async with session_factory() as session:
            await NotificationSettingsService(session).save(
                owner.organization_id,
                owner.user_id,
                (
                    await NotificationSettingsService(session).get(
                        owner.organization_id, owner.user_id
                    )
                ).model_copy(update={"content_mode": "EXTENDED"}),
            )
    _, alpha_analysis = await add_analysis(session_factory, alpha, score=90, title="Alpha secret")
    _, beta_analysis = await add_analysis(session_factory, beta, score=90, title="Beta secret")
    # A row for alpha that points at beta's analysis (corrupted or forged payload).
    async with session_factory() as session:
        await enqueue(
            session,
            alpha.organization_id,
            alpha.user_id,
            NotificationCategory.URGENT_EMAIL,
            "analysis:forged",
            {"analysis_id": str(beta_analysis), "score": 90},
            datetime.now(UTC),
        )
        await session.commit()
    worker, transport, _ = stack(session_factory)
    await worker.run_cycle()
    by_chat = {}
    for message in transport.sent:
        by_chat.setdefault(message.chat_id, []).append(message.text)
    assert all("Beta secret" not in text for text in by_chat.get(CHAT, []))
    assert all("Alpha secret" not in text for text in by_chat.get(CHAT + 1, []))
    assert any("Alpha secret" in text for text in by_chat[CHAT])
    assert any("Beta secret" in text for text in by_chat[CHAT + 1])
    forged = next(r for r in await outbox_rows(session_factory) if r.dedup_key == "analysis:forged")
    assert forged.status == "SKIPPED"
