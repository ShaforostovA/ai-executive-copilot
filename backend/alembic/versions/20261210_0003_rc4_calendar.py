"""RC4 Yandex Calendar collections, events and sync state."""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261210_0003"
down_revision: str | None = "20261126_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "calendar_calendars",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("calendar_id", sa.String(64), nullable=False),
        sa.Column("href", sa.Text(), nullable=False),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("color", sa.String(64)),
        sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sync_token", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["connection_id"], ["connections.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("connection_id", "calendar_id", name="uq_calendar_calendars_external"),
    )
    op.create_index("ix_calendar_calendars_connection_id", "calendar_calendars", ["connection_id"])
    op.create_table(
        "calendar_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("calendar_id", sa.Uuid(), nullable=False),
        sa.Column("source_message_id", sa.Uuid(), unique=True),
        sa.Column("uid", sa.String(255), nullable=False),
        sa.Column("occurrence_id", sa.String(512), nullable=False),
        sa.Column("resource_href", sa.Text(), nullable=False),
        sa.Column("etag", sa.String(512)),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("summary", sa.String(1000), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("location", sa.String(1000)),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("time_zone", sa.String(128), nullable=False),
        sa.Column("all_day", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(32), nullable=False, server_default="CONFIRMED"),
        sa.Column("recurrence_rule", sa.Text()),
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_modified", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["calendar_id"], ["calendar_calendars.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_message_id"], ["source_messages.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("calendar_id", "occurrence_id", name="uq_calendar_events_occurrence"),
    )
    op.create_index(
        "ix_calendar_events_owner_start",
        "calendar_events",
        ["organization_id", "owner_id", "start_at"],
    )
    op.create_index(
        "ix_calendar_events_resource",
        "calendar_events",
        ["organization_id", "owner_id", "resource_href"],
    )
    op.create_table(
        "calendar_sync_state",
        sa.Column("connection_id", sa.Uuid(), primary_key=True),
        sa.Column("last_window_start", sa.DateTime(timezone=True)),
        sa.Column("last_window_end", sa.DateTime(timezone=True)),
        sa.Column("last_successful_sync_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(["connection_id"], ["connections.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("calendar_sync_state")
    op.drop_table("calendar_events")
    op.drop_table("calendar_calendars")
