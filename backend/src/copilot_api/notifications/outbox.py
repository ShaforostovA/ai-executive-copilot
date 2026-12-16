"""PostgreSQL notification outbox (docs/TELEGRAM_NOTIFICATION_WORKER.md)."""

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.notifications.categories import (
    DeliveryError,
    DeliveryStatus,
    NotificationCategory,
)
from copilot_api.telegram.models import NotificationOutbox, TelegramLink

CLAIMABLE = (
    DeliveryStatus.PENDING.value,
    DeliveryStatus.RETRY.value,
    DeliveryStatus.DEFERRED.value,
)


class Delivery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notification_id: UUID
    category: NotificationCategory
    status: DeliveryStatus
    attempts: int
    created_at: AwareDatetime
    sent_at: AwareDatetime | None
    next_attempt_at: AwareDatetime | None
    last_error: DeliveryError | None


async def enqueue(
    session: AsyncSession,
    organization_id: UUID,
    owner_id: UUID,
    category: NotificationCategory,
    dedup_key: str,
    payload: dict[str, Any],
    now: datetime | None = None,
    *,
    next_attempt_at: datetime | None = None,
) -> UUID | None:
    """Insert once per (owner, dedup_key). Returns None for duplicates. Caller commits."""
    now = now or datetime.now(UTC)
    next_attempt_at = next_attempt_at or now
    result = await session.execute(
        insert(NotificationOutbox)
        .values(
            organization_id=organization_id,
            owner_id=owner_id,
            category=category.value,
            dedup_key=dedup_key[:200],
            status=DeliveryStatus.PENDING.value,
            payload=payload,
            attempts=0,
            next_attempt_at=next_attempt_at,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_notification_outbox_dedup")
        .returning(NotificationOutbox.id)
    )
    return result.scalar_one_or_none()


async def claim_batch(
    session: AsyncSession,
    *,
    limit: int,
    lease: timedelta,
    now: datetime | None = None,
    notification_id: UUID | None = None,
    max_attempts: int | None = None,
) -> list[NotificationOutbox]:
    """Lease due rows with `FOR UPDATE SKIP LOCKED`; safe for several worker instances.

    Rows left in SENDING by a crashed worker are reclaimed after the lease expires; this is the
    case that may produce a duplicate Telegram message (at-least-once delivery).
    """
    now = now or datetime.now(UTC)
    due = or_(
        and_(NotificationOutbox.status.in_(CLAIMABLE), NotificationOutbox.next_attempt_at <= now),
        and_(
            NotificationOutbox.status == DeliveryStatus.SENDING.value,
            NotificationOutbox.lease_until < now,
        ),
    )
    query = select(NotificationOutbox).where(due)
    if notification_id is not None:
        query = query.where(NotificationOutbox.id == notification_id)
    rows = (
        (
            await session.execute(
                query.order_by(NotificationOutbox.next_attempt_at, NotificationOutbox.created_at)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    claimed: list[NotificationOutbox] = []
    for row in rows:
        if row.status == DeliveryStatus.SENDING.value:
            # The previous holder crashed or stalled mid-delivery: count it as an attempt so a
            # row that keeps killing workers ends up FAILED instead of looping forever.
            row.attempts += 1
            if max_attempts is not None and row.attempts >= max_attempts:
                row.status = DeliveryStatus.FAILED.value
                row.last_error = DeliveryError.UNKNOWN.value
                row.lease_until = None
                row.updated_at = now
                continue
        row.status = DeliveryStatus.SENDING.value
        row.lease_until = now + lease
        row.updated_at = now
        claimed.append(row)
    await session.commit()
    return claimed


async def finish(
    session: AsyncSession,
    notification_id: UUID,
    status: DeliveryStatus,
    *,
    now: datetime | None = None,
    attempted: bool = False,
    next_attempt_at: datetime | None = None,
    error: DeliveryError | None = None,
    telegram_message_id: int | None = None,
    lease_until: datetime | None = None,
) -> None:
    """Record the outcome of a leased row. Only rows still in SENDING are updated.

    With `lease_until` only the holder of that lease may write: a worker whose lease expired and
    was taken over by another worker cannot overwrite the newer outcome.
    """
    now = now or datetime.now(UTC)
    values: dict[str, Any] = {
        "status": status.value,
        "lease_until": None,
        "updated_at": now,
        "last_error": error.value if error else None,
    }
    if attempted:
        values["attempts"] = NotificationOutbox.attempts + 1
    if next_attempt_at is not None:
        values["next_attempt_at"] = next_attempt_at
    if status is DeliveryStatus.SENT:
        values["sent_at"] = now
        values["telegram_message_id"] = telegram_message_id
    conditions = [
        NotificationOutbox.id == notification_id,
        NotificationOutbox.status == DeliveryStatus.SENDING.value,
    ]
    if lease_until is not None:
        conditions.append(NotificationOutbox.lease_until == lease_until)
    await session.execute(update(NotificationOutbox).where(*conditions).values(**values))
    await session.commit()


class SendGuard(StrEnum):
    OK = "OK"
    LEASE_LOST = "LEASE_LOST"  # another worker owns the row now: do nothing
    LINK_CHANGED = "LINK_CHANGED"  # unlinked, relinked or chat changed: cancel


async def hold_for_send(
    session: AsyncSession,
    notification_id: UUID,
    lease_until: datetime | None,
    link_id: UUID,
    chat_id: int,
) -> SendGuard:
    """Inside an open transaction, re-check right before the Bot API call.

    Locks the outbox row (FOR UPDATE) and the Telegram link (FOR SHARE) until the caller's
    transaction ends, so an unlink or relink committed in the web app either happens before the
    check (message cancelled) or waits until the message is sent.
    """
    owned = (
        await session.execute(
            select(NotificationOutbox.id)
            .where(
                NotificationOutbox.id == notification_id,
                NotificationOutbox.status == DeliveryStatus.SENDING.value,
                NotificationOutbox.lease_until == lease_until,
            )
            .with_for_update()
        )
    ).first()
    if owned is None:
        return SendGuard.LEASE_LOST
    linked = (
        await session.execute(
            select(TelegramLink.id)
            .where(
                TelegramLink.id == link_id,
                TelegramLink.status == "ACTIVE",
                TelegramLink.chat_id == chat_id,
            )
            .with_for_update(read=True)
        )
    ).first()
    return SendGuard.OK if linked is not None else SendGuard.LINK_CHANGED


async def deliveries(
    session: AsyncSession,
    organization_id: UUID,
    owner_id: UUID,
    limit: int = 20,
) -> list[Delivery]:
    rows = (
        (
            await session.execute(
                select(NotificationOutbox)
                .where(
                    NotificationOutbox.organization_id == organization_id,
                    NotificationOutbox.owner_id == owner_id,
                )
                .order_by(NotificationOutbox.created_at.desc(), NotificationOutbox.id)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    finished = {
        DeliveryStatus.SENT.value,
        DeliveryStatus.FAILED.value,
        DeliveryStatus.CANCELLED.value,
        DeliveryStatus.SKIPPED.value,
    }
    return [
        Delivery(
            notification_id=row.id,
            category=NotificationCategory(row.category),
            status=DeliveryStatus(row.status),
            attempts=row.attempts,
            created_at=row.created_at,
            sent_at=row.sent_at,
            next_attempt_at=None if row.status in finished else row.next_attempt_at,
            last_error=DeliveryError(row.last_error) if row.last_error else None,
        )
        for row in rows
    ]


async def get_status(session: AsyncSession, notification_id: UUID) -> DeliveryStatus | None:
    status = (
        await session.execute(
            select(NotificationOutbox.status).where(NotificationOutbox.id == notification_id)
        )
    ).scalar_one_or_none()
    return DeliveryStatus(status) if status else None
