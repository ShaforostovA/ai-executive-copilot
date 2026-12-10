"""Two-step Telegram account linking (docs/architecture/TELEGRAM_INTEGRATION.md, R4)."""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.notifications.categories import DeliveryError, DeliveryStatus
from copilot_api.telegram.models import (
    NotificationOutbox,
    NotificationState,
    TelegramLink,
    TelegramLinkToken,
)

TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
_CANCELLABLE = (
    DeliveryStatus.PENDING.value,
    DeliveryStatus.DEFERRED.value,
    DeliveryStatus.RETRY.value,
)


class LinkStatus(StrEnum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class StartOutcome(StrEnum):
    PENDING_CREATED = "PENDING_CREATED"
    INVALID_TOKEN = "INVALID_TOKEN"
    NOT_PRIVATE_CHAT = "NOT_PRIVATE_CHAT"


class LinkingError(Exception):
    pass


class NoPendingLinkError(LinkingError):
    pass


@dataclass(frozen=True)
class IssuedToken:
    token: str
    expires_at: datetime


@dataclass(frozen=True)
class LinkSnapshot:
    pending: TelegramLink | None
    active: TelegramLink | None


def hash_link_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def telegram_user_hint(telegram_user_id: int) -> str:
    return "•••" + str(abs(telegram_user_id))[-4:]


class TelegramLinkService:
    def __init__(
        self,
        session: AsyncSession,
        *,
        token_ttl: timedelta = timedelta(minutes=10),
        pending_ttl: timedelta = timedelta(minutes=10),
    ) -> None:
        self.session = session
        self.token_ttl = token_ttl
        self.pending_ttl = pending_ttl

    async def issue_token(
        self,
        organization_id: UUID,
        owner_id: UUID,
        now: datetime | None = None,
    ) -> IssuedToken:
        now = now or datetime.now(UTC)
        await self.session.execute(
            update(TelegramLinkToken)
            .where(
                TelegramLinkToken.organization_id == organization_id,
                TelegramLinkToken.owner_id == owner_id,
                TelegramLinkToken.consumed_at.is_(None),
                TelegramLinkToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        token = secrets.token_urlsafe(32)
        expires_at = now + self.token_ttl
        self.session.add(
            TelegramLinkToken(
                organization_id=organization_id,
                owner_id=owner_id,
                token_hash=hash_link_token(token),
                expires_at=expires_at,
            )
        )
        await self.session.commit()
        return IssuedToken(token=token, expires_at=expires_at)

    async def consume_start(
        self,
        token: str,
        *,
        telegram_user_id: int,
        chat_id: int,
        chat_type: str,
        username: str | None,
        now: datetime | None = None,
    ) -> StartOutcome:
        """Atomically consume a token and create a PENDING link awaiting web confirmation."""
        if chat_type != "private" or chat_id != telegram_user_id:
            return StartOutcome.NOT_PRIVATE_CHAT
        if not TOKEN_PATTERN.fullmatch(token):
            return StartOutcome.INVALID_TOKEN
        now = now or datetime.now(UTC)
        token_hash = hash_link_token(token)
        record = (
            await self.session.execute(
                select(TelegramLinkToken)
                .where(TelegramLinkToken.token_hash == token_hash)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if (
            record is None
            or not hmac.compare_digest(record.token_hash, token_hash)
            or record.consumed_at is not None
            or record.invalidated_at is not None
            or record.expires_at <= now
        ):
            await self.session.rollback()
            return StartOutcome.INVALID_TOKEN
        record.consumed_at = now
        # Close older pending requests of this owner and of this Telegram user.
        await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.status == LinkStatus.PENDING.value,
                (
                    (TelegramLink.organization_id == record.organization_id)
                    & (TelegramLink.owner_id == record.owner_id)
                )
                | (TelegramLink.telegram_user_id == telegram_user_id),
            )
            .values(status=LinkStatus.EXPIRED.value, closed_at=now, close_reason="superseded")
        )
        self.session.add(
            TelegramLink(
                organization_id=record.organization_id,
                owner_id=record.owner_id,
                telegram_user_id=telegram_user_id,
                chat_id=chat_id,
                telegram_username=(username or None) and username[:64],
                status=LinkStatus.PENDING.value,
                requested_at=now,
                pending_expires_at=now + self.pending_ttl,
            )
        )
        try:
            await self.session.commit()
        except IntegrityError:
            await self.session.rollback()
            return StartOutcome.INVALID_TOKEN
        return StartOutcome.PENDING_CREATED

    async def snapshot(
        self,
        organization_id: UUID,
        owner_id: UUID,
        now: datetime | None = None,
    ) -> LinkSnapshot:
        now = now or datetime.now(UTC)
        rows = (
            (
                await self.session.execute(
                    select(TelegramLink).where(
                        TelegramLink.organization_id == organization_id,
                        TelegramLink.owner_id == owner_id,
                        TelegramLink.status.in_(
                            (LinkStatus.PENDING.value, LinkStatus.ACTIVE.value)
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        pending = next(
            (
                link
                for link in rows
                if link.status == LinkStatus.PENDING.value
                and link.pending_expires_at is not None
                and link.pending_expires_at > now
            ),
            None,
        )
        active = next((link for link in rows if link.status == LinkStatus.ACTIVE.value), None)
        return LinkSnapshot(pending=pending, active=active)

    async def confirm(
        self,
        organization_id: UUID,
        owner_id: UUID,
        now: datetime | None = None,
    ) -> TelegramLink:
        now = now or datetime.now(UTC)
        pending = (
            await self.session.execute(
                select(TelegramLink)
                .where(
                    TelegramLink.organization_id == organization_id,
                    TelegramLink.owner_id == owner_id,
                    TelegramLink.status == LinkStatus.PENDING.value,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if (
            pending is None
            or pending.pending_expires_at is None
            or pending.pending_expires_at <= now
        ):
            if pending is not None:
                pending.status = LinkStatus.EXPIRED.value
                pending.closed_at = now
                pending.close_reason = "expired"
                await self.session.commit()
            else:
                await self.session.rollback()
            raise NoPendingLinkError("No pending Telegram link to confirm.")
        replaced = (
            (
                await self.session.execute(
                    select(TelegramLink)
                    .where(
                        TelegramLink.status == LinkStatus.ACTIVE.value,
                        (
                            (TelegramLink.organization_id == organization_id)
                            & (TelegramLink.owner_id == owner_id)
                        )
                        | (TelegramLink.telegram_user_id == pending.telegram_user_id),
                    )
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        for link in replaced:
            link.status = LinkStatus.REVOKED.value
            link.closed_at = now
            link.close_reason = "replaced"
        await self.session.flush()
        for link in replaced:
            if (link.organization_id, link.owner_id) != (organization_id, owner_id):
                await self._cancel_outbox(link.organization_id, link.owner_id, now)
        pending.status = LinkStatus.ACTIVE.value
        pending.linked_at = now
        pending.pending_expires_at = None
        # Start notifications from now: history is never broadcast after (re)linking.
        await self.session.execute(
            insert(NotificationState)
            .values(organization_id=organization_id, owner_id=owner_id, analysis_watermark_at=now)
            .on_conflict_do_update(
                index_elements=["organization_id", "owner_id"],
                set_={
                    "analysis_watermark_at": now,
                    "analysis_watermark_id": None,
                    "updated_at": now,
                },
            )
        )
        await self.session.commit()
        return pending

    async def reject(
        self,
        organization_id: UUID,
        owner_id: UUID,
        now: datetime | None = None,
    ) -> None:
        now = now or datetime.now(UTC)
        await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.organization_id == organization_id,
                TelegramLink.owner_id == owner_id,
                TelegramLink.status == LinkStatus.PENDING.value,
            )
            .values(status=LinkStatus.REJECTED.value, closed_at=now, close_reason="rejected")
        )
        await self.session.commit()

    async def unlink(
        self,
        organization_id: UUID,
        owner_id: UUID,
        *,
        reason: str = "unlinked",
        now: datetime | None = None,
    ) -> bool:
        now = now or datetime.now(UTC)
        result = await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.organization_id == organization_id,
                TelegramLink.owner_id == owner_id,
                TelegramLink.status.in_((LinkStatus.PENDING.value, LinkStatus.ACTIVE.value)),
            )
            .values(status=LinkStatus.REVOKED.value, closed_at=now, close_reason=reason[:32])
            .returning(TelegramLink.id)
        )
        changed = bool(result.all())
        await self.session.execute(
            update(TelegramLinkToken)
            .where(
                TelegramLinkToken.organization_id == organization_id,
                TelegramLinkToken.owner_id == owner_id,
                TelegramLinkToken.consumed_at.is_(None),
                TelegramLinkToken.invalidated_at.is_(None),
            )
            .values(invalidated_at=now)
        )
        await self._cancel_outbox(organization_id, owner_id, now)
        await self.session.commit()
        return changed

    async def revoke_link(self, link_id: UUID, *, reason: str, now: datetime | None = None) -> bool:
        """Revoke exactly this link if it is still ACTIVE (e.g. the bot was blocked in that chat).

        A newer link the owner created meanwhile is left untouched, and so is its queue.
        """
        now = now or datetime.now(UTC)
        revoked = (
            await self.session.execute(
                update(TelegramLink)
                .where(TelegramLink.id == link_id, TelegramLink.status == LinkStatus.ACTIVE.value)
                .values(status=LinkStatus.REVOKED.value, closed_at=now, close_reason=reason[:32])
                .returning(TelegramLink.organization_id, TelegramLink.owner_id)
            )
        ).first()
        if revoked is not None:
            await self._cancel_outbox(revoked.organization_id, revoked.owner_id, now)
        await self.session.commit()
        return revoked is not None

    async def active_link_for_telegram_user(self, telegram_user_id: int) -> TelegramLink | None:
        return (
            await self.session.execute(
                select(TelegramLink).where(
                    TelegramLink.telegram_user_id == telegram_user_id,
                    TelegramLink.status == LinkStatus.ACTIVE.value,
                )
            )
        ).scalar_one_or_none()

    async def active_link_for_owner(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> TelegramLink | None:
        return (
            await self.session.execute(
                select(TelegramLink).where(
                    TelegramLink.organization_id == organization_id,
                    TelegramLink.owner_id == owner_id,
                    TelegramLink.status == LinkStatus.ACTIVE.value,
                )
            )
        ).scalar_one_or_none()

    async def expire_stale_pending(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        result = await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.status == LinkStatus.PENDING.value,
                TelegramLink.pending_expires_at <= now,
            )
            .values(status=LinkStatus.EXPIRED.value, closed_at=now, close_reason="expired")
            .returning(TelegramLink.id)
        )
        count = len(result.all())
        await self.session.commit()
        return count

    async def _cancel_outbox(self, organization_id: UUID, owner_id: UUID, now: datetime) -> None:
        await self.session.execute(
            update(NotificationOutbox)
            .where(
                NotificationOutbox.organization_id == organization_id,
                NotificationOutbox.owner_id == owner_id,
                NotificationOutbox.status.in_(_CANCELLABLE),
            )
            .values(
                status=DeliveryStatus.CANCELLED.value,
                last_error=DeliveryError.NOT_LINKED.value,
                lease_until=None,
                updated_at=now,
            )
        )
