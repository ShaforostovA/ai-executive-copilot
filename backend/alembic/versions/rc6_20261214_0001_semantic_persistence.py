"""RC6 semantic indexing outbox and persistent assistant history.

Parent: `rc8_20261214_0001` (RC8 persistence). Single linear graph, no parallel heads.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "rc6_20261214_0001"
down_revision: str | None = "rc8_20261214_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

JOB_STATUSES = ("QUEUED", "LEASED", "RETRY", "SUCCEEDED", "FAILED")


def _owner_columns() -> list[sa.Column]:
    return [
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
    ]


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    ]


def _owner_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
            name=f"fk_{table}_organization",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            ondelete="CASCADE",
            name=f"fk_{table}_owner",
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "semantic_source_generations",
        *_owner_columns(),
        sa.Column("source_type", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        *_owner_fks("semantic_source_generations"),
        sa.UniqueConstraint(
            "organization_id",
            "owner_id",
            "source_type",
            "source_id",
            name="uq_semantic_source_generation_key",
        ),
    )
    op.create_table(
        "semantic_index_jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        *_owner_columns(),
        sa.Column("source_type", sa.String(64), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("operation", sa.String(8), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.SmallInteger(), nullable=False),
        sa.Column("max_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_owner", sa.String(96), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        *_owner_fks("semantic_index_jobs"),
        sa.CheckConstraint("operation IN ('UPSERT','DELETE')", name="operation"),
        sa.CheckConstraint(f"status IN {JOB_STATUSES}", name="status"),
        sa.CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10", name="attempts"),
        sa.CheckConstraint(
            "status <> 'LEASED' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL)",
            name="lease_complete",
        ),
        sa.Index("ix_semantic_index_jobs_due", "status", "next_attempt_at"),
        sa.Index(
            "uq_semantic_index_jobs_active_source",
            "organization_id",
            "owner_id",
            "source_type",
            "source_id",
            unique=True,
            postgresql_where=sa.text("status IN ('QUEUED','LEASED','RETRY')"),
        ),
    )
    op.create_table(
        "assistant_conversations",
        sa.Column("conversation_id", sa.Uuid(), primary_key=True),
        *_owner_columns(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *_timestamps(),
        *_owner_fks("assistant_conversations"),
        sa.Index(
            "ix_assistant_conversations_owner_updated",
            "organization_id",
            "owner_id",
            "updated_at",
        ),
        sa.Index("ix_assistant_conversations_expires", "expires_at"),
    )
    op.create_table(
        "assistant_messages",
        sa.Column("message_id", sa.Uuid(), primary_key=True),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        *_owner_columns(),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["assistant_conversations.conversation_id"],
            ondelete="CASCADE",
            name="fk_assistant_messages_conversation",
        ),
        *_owner_fks("assistant_messages"),
        sa.CheckConstraint("role IN ('user','assistant')", name="role"),
        sa.CheckConstraint("length(content) BETWEEN 1 AND 10000", name="content_length"),
        sa.Index("ix_assistant_messages_conversation_created", "conversation_id", "created_at"),
    )


def downgrade() -> None:
    op.drop_table("assistant_messages")
    op.drop_table("assistant_conversations")
    op.drop_table("semantic_index_jobs")
    op.drop_table("semantic_source_generations")
