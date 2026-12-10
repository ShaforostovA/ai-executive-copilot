"""RC5 Telegram account linking and notification outbox.

Branches from 20261126_0002 in parallel with RC4 `20261210_0003`. After both are merged
into main, create a merge revision (see docs/RC5_HANDOFF.md).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "rc5_20261210_0001"
down_revision: str | None = "20261126_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPEN = sa.text("status IN ('PENDING', 'ACTIVE')")


def _owner_columns() -> list[sa.Column]:
    return [
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "telegram_link_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        *_owner_columns(),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_telegram_link_tokens_owner", "telegram_link_tokens", ["organization_id", "owner_id"]
    )

    op.create_table(
        "telegram_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        *_owner_columns(),
        sa.Column("telegram_user_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("telegram_username", sa.String(64)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True)),
        sa.Column("linked_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("close_reason", sa.String(32)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "uq_telegram_links_owner_open",
        "telegram_links",
        ["organization_id", "owner_id", "status"],
        unique=True,
        postgresql_where=_OPEN,
    )
    op.create_index(
        "uq_telegram_links_user_open",
        "telegram_links",
        ["telegram_user_id", "status"],
        unique=True,
        postgresql_where=_OPEN,
    )
    op.create_index("ix_telegram_links_owner", "telegram_links", ["organization_id", "owner_id"])

    op.create_table(
        "notification_settings",
        *_owner_columns(),
        sa.Column("urgent_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("meetings_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("deadlines_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "integration_errors_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "morning_digest_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("morning_digest_time", sa.Time(), nullable=False),
        sa.Column(
            "evening_summary_enabled", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("evening_summary_time", sa.Time(), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("quiet_hours_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("quiet_start", sa.Time(), nullable=False),
        sa.Column("quiet_end", sa.Time(), nullable=False),
        sa.Column("min_score", sa.SmallInteger(), nullable=False),
        sa.Column("content_mode", sa.String(16), nullable=False),
        sa.Column("muted_until", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("organization_id", "owner_id", name="pk_notification_settings"),
        sa.CheckConstraint(
            "min_score BETWEEN 0 AND 100", name="ck_notification_settings_min_score"
        ),
    )

    op.create_table(
        "notification_state",
        *_owner_columns(),
        sa.Column("analysis_watermark_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("analysis_watermark_id", sa.Uuid()),
        sa.Column("last_morning_digest_on", sa.Date()),
        sa.Column("last_evening_summary_on", sa.Date()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("organization_id", "owner_id", name="pk_notification_state"),
    )

    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        *_owner_columns(),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("dedup_key", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("telegram_message_id", sa.BigInteger()),
        sa.Column("last_error", sa.String(32)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "organization_id", "owner_id", "dedup_key", name="uq_notification_outbox_dedup"
        ),
    )
    op.create_index(
        "ix_notification_outbox_due", "notification_outbox", ["status", "next_attempt_at"]
    )
    op.create_index(
        "ix_notification_outbox_owner_created",
        "notification_outbox",
        ["organization_id", "owner_id", "created_at"],
    )

    op.create_table(
        "telegram_bot_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("last_update_id", sa.BigInteger()),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )

    op.create_table(
        "telegram_mock_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("reply_markup", postgresql.JSONB()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index("ix_telegram_mock_messages_chat", "telegram_mock_messages", ["chat_id", "id"])


def downgrade() -> None:
    op.drop_table("telegram_mock_messages")
    op.drop_table("telegram_bot_state")
    op.drop_table("notification_outbox")
    op.drop_table("notification_state")
    op.drop_table("notification_settings")
    op.drop_table("telegram_links")
    op.drop_table("telegram_link_tokens")
