from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from copilot_api.infrastructure.database.base import Base
from copilot_api.schemas.common import DataOrigin, IntegrationState


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    slug: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class SystemPolicy(Base):
    __tablename__ = "system_policy"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    config: Mapped[dict] = mapped_column(JSONB)


class ControlEvent(Base):
    __tablename__ = "control_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor: Mapped[UUID | None] = mapped_column(Uuid)
    organization_id: Mapped[UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(128))


class User(Base):
    access_role: Mapped[str] = mapped_column(String(16), server_default="user")
    preferences: Mapped[dict] = mapped_column(JSONB, server_default="{}")
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("organization_id", "email"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
    )
    email: Mapped[str] = mapped_column(String(320))
    password_hash: Mapped[str] = mapped_column(String(512))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class Connection(Base):
    __tablename__ = "connections"
    __table_args__ = (Index("ix_connections_owner", "organization_id", "owner_id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    owner_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    provider: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(
        String(32),
        default=IntegrationState.NOT_CONFIGURED.value,
    )
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detail: Mapped[str] = mapped_column(String(1000))
    data_origin: Mapped[str] = mapped_column(
        String(16),
        default=DataOrigin.LIVE.value,
    )
    provider_account_id: Mapped[str | None] = mapped_column(String(320))
    mail_options: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    folder: Mapped[str | None] = mapped_column(String(255))
    sync_cursor: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class SourceMessage(Base):
    hidden: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    manual_score: Mapped[int | None] = mapped_column(Integer)
    __tablename__ = "source_messages"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "owner_id",
            "source_type",
            "external_id",
            name="uq_source_messages_owner_external",
        ),
        Index("ix_source_messages_owner", "organization_id", "owner_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    owner_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    connection_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("connections.id", ondelete="SET NULL"),
    )
    external_id: Mapped[str] = mapped_column(String(512))
    source_type: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(1000))
    content: Mapped[str] = mapped_column(String)
    source_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_url: Mapped[str | None] = mapped_column(String(2048))
    data_origin: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class AnalysisResult(Base):
    __tablename__ = "analysis_results"
    __table_args__ = (Index("ix_analysis_results_owner", "organization_id", "owner_id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    owner_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    source_message_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("source_messages.id", ondelete="CASCADE"),
        unique=True,
    )
    score: Mapped[int] = mapped_column(Integer)
    summary: Mapped[str] = mapped_column(String)
    importance_reason: Mapped[str] = mapped_column(String)
    next_step: Mapped[str] = mapped_column(String)
    model: Mapped[str] = mapped_column(String(200))
    data_origin: Mapped[str] = mapped_column(String(16))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_text: Mapped[str | None] = mapped_column(String(500))
    deadline_timezone: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AIRequest(Base):
    __tablename__ = "ai_requests"
    __table_args__ = (
        Index("ix_ai_requests_owner_created", "organization_id", "owner_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    owner_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(UTC),
    )


class IntegrationCredential(Base):
    __tablename__ = "integration_credentials"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    connection_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("connections.id", ondelete="CASCADE"),
        unique=True,
    )
    ciphertext: Mapped[str] = mapped_column(String(4096))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )


class CalendarCollection(Base):
    __tablename__ = "calendar_calendars"
    __table_args__ = (
        UniqueConstraint("connection_id", "calendar_id", name="uq_calendar_calendars_external"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    connection_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("connections.id", ondelete="CASCADE"),
        index=True,
    )
    calendar_id: Mapped[str] = mapped_column(String(64))
    href: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(String(500))
    color: Mapped[str | None] = mapped_column(String(64))
    selected: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_token: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CalendarEventRecord(Base):
    __tablename__ = "calendar_events"
    __table_args__ = (
        UniqueConstraint("calendar_id", "occurrence_id", name="uq_calendar_events_occurrence"),
        Index("ix_calendar_events_owner_start", "organization_id", "owner_id", "start_at"),
        Index("ix_calendar_events_resource", "organization_id", "owner_id", "resource_href"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("organizations.id", ondelete="CASCADE"),
    )
    owner_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    calendar_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("calendar_calendars.id", ondelete="CASCADE"),
    )
    source_message_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("source_messages.id", ondelete="SET NULL"),
        unique=True,
    )
    uid: Mapped[str] = mapped_column(String(255))
    occurrence_id: Mapped[str] = mapped_column(String(512))
    resource_href: Mapped[str] = mapped_column(Text)
    etag: Mapped[str | None] = mapped_column(String(512))
    content_hash: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(1000))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    time_zone: Mapped[str] = mapped_column(String(128))
    all_day: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="CONFIRMED")
    recurrence_rule: Mapped[str | None] = mapped_column(Text)
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    last_modified: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )


class CalendarSyncState(Base):
    __tablename__ = "calendar_sync_state"

    connection_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("connections.id", ondelete="CASCADE"),
        primary_key=True,
    )
    last_window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def selected_source():
    """Filter stored calendar sources at read time, including stale vector candidates."""
    from sqlalchemy import select

    active = (
        select(CalendarEventRecord.id)
        .join(CalendarCollection, CalendarEventRecord.calendar_id == CalendarCollection.id)
        .where(
            CalendarEventRecord.source_message_id == SourceMessage.id,
            CalendarEventRecord.organization_id == SourceMessage.organization_id,
            CalendarEventRecord.owner_id == SourceMessage.owner_id,
            CalendarCollection.selected.is_(True),
            CalendarEventRecord.status != "CANCELLED",
        )
        .correlate(SourceMessage)
        .exists()
    )
    return (SourceMessage.source_type != "yandex_calendar") | active
