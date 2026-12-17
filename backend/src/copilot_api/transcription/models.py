"""RC8.2 PostgreSQL models. Migration: `rc8_20261214_0001` (down_revision `20261210_0004`).

Tenant consistency is enforced by the database, not only by queries:

* `meeting_recordings` has `UNIQUE (id, organization_id, owner_id)`; every child table carries
  the same three columns and references that key with a composite foreign key, so a child row
  can never belong to another owner than its recording;
* `transcript_segments` and `minutes_items` expose `UNIQUE (id, recording_id)`, and
  `minutes_item_sources` references both with `(…, recording_id)` composite keys, so a minutes
  item can cite only segments of its own recording. Deleting or replacing segments cascades to
  the citations: an old citation can never silently point at new, unrelated text.
"""

from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from copilot_api.infrastructure.database import models as _core_models  # noqa: F401
from copilot_api.infrastructure.database.base import Base

# `_core_models` registers organizations/users in the shared metadata: the worker process
# imports only RC8 modules, and the foreign keys must resolve there too.

RECORDING_STATUSES = (
    "UPLOADING",
    "UPLOADED",
    "PROCESSING",
    "ANALYZING",
    "READY",
    "FAILED",
    "CANCELLED",
)
STAGES = (
    "QUEUED",
    "PROBING",
    "TRANSCODING",
    "TRANSCRIBING",
    "DIARIZING",
    "EXTRACTING_MINUTES",
    "DONE",
)
JOB_STATUSES = ("QUEUED", "LEASED", "RETRY", "SUCCEEDED", "FAILED", "CANCELLED")
ACTIVE_JOB_STATUSES = ("QUEUED", "LEASED", "RETRY")
# Closed list: nothing else (no exception text, no path) is ever stored as an error.
ERROR_CODES = (
    "unsupported_format",
    "too_long",
    "no_audio",
    "media_timeout",
    "engine_unavailable",
    "insufficient_storage",
    "timeout",
    "worker_crashed",
    "consent_mismatch",
    "audio_missing",
    "ai_limit",
    "unknown",
)
AUDIO_FORMATS = ("wav", "mp3", "m4a", "ogg", "flac", "webm")
AUDIO_STATES = ("pending", "present", "deleted")
RETENTION_POLICIES = ("delete_after_processing", "keep_for_playback", "custom")
ITEM_KINDS = ("decision", "action_item")
ITEM_ORIGINS = ("ai", "user")
REVIEW_STATES = ("proposed", "confirmed", "rejected")
MINUTES_SCHEMA_VERSION = 1


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _owner_key(table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["recording_id", "organization_id", "owner_id"],
        [
            "meeting_recordings.id",
            "meeting_recordings.organization_id",
            "meeting_recordings.owner_id",
        ],
        ondelete="CASCADE",
        name=f"fk_{table}_recording_owner",
    )


class MeetingRecording(Base):
    __tablename__ = "meeting_recordings"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        UniqueConstraint(
            "id", "organization_id", "owner_id", name="uq_meeting_recordings_owner_key"
        ),
        CheckConstraint(_in("status", RECORDING_STATUSES), name="status"),
        CheckConstraint(_in("stage", STAGES), name="stage"),
        CheckConstraint(_in("audio_format", AUDIO_FORMATS), name="audio_format"),
        CheckConstraint(_in("audio_status", AUDIO_STATES), name="audio_status"),
        CheckConstraint(_in("retention_policy", RETENTION_POLICIES), name="retention_policy"),
        CheckConstraint(
            f"error_code IS NULL OR {_in('error_code', ERROR_CODES)}", name="error_code"
        ),
        CheckConstraint("language IN ('ru', 'en')", name="language"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint("progress_percent BETWEEN 0 AND 100", name="progress"),
        CheckConstraint("retention_hours BETWEEN 0 AND 720", name="retention_hours"),
        CheckConstraint(
            "expected_speakers IS NULL OR expected_speakers BETWEEN 1 AND 20",
            name="expected_speakers",
        ),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration"),
        Index(
            "ix_meeting_recordings_owner_created",
            "organization_id",
            "owner_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index("ix_meeting_recordings_audio_expiry", "audio_status", "audio_delete_after"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="CASCADE")
    )
    owner_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    file_name: Mapped[str] = mapped_column(String(120))
    audio_format: Mapped[str] = mapped_column(String(8))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[UUID] = mapped_column(Uuid, unique=True, default=uuid4)
    audio_status: Mapped[str] = mapped_column(String(10), default="pending")
    audio_delete_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retention_policy: Mapped[str] = mapped_column(String(24))
    retention_hours: Mapped[int] = mapped_column(Integer, default=0)
    upload_token: Mapped[UUID | None] = mapped_column(Uuid)
    upload_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str] = mapped_column(String(5), default="ru")
    diarize: Mapped[bool] = mapped_column(Boolean, default=True)
    expected_speakers: Mapped[int | None] = mapped_column(SmallInteger)
    meeting_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    meeting_timezone: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="UPLOADING")
    stage: Mapped[str] = mapped_column(String(24), default="QUEUED")
    progress_percent: Mapped[int] = mapped_column(SmallInteger, default=0)
    error_code: Mapped[str | None] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    transcript_provider: Mapped[str | None] = mapped_column(String(32))
    transcript_model: Mapped[str | None] = mapped_column(String(64))
    transcript_revision: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RecordingConsent(Base):
    __tablename__ = "recording_consents"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        _owner_key("recording_consents"),
        UniqueConstraint("recording_id", name="uq_recording_consents_recording"),
        CheckConstraint(_in("retention_policy", RETENTION_POLICIES), name="retention_policy"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    recording_id: Mapped[UUID] = mapped_column(Uuid)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    consent_text_version: Mapped[str] = mapped_column(String(32))
    provider: Mapped[str] = mapped_column(String(32))
    audio_leaves_infrastructure: Mapped[bool] = mapped_column(Boolean)
    processor: Mapped[str | None] = mapped_column(String(200))
    retention_policy: Mapped[str] = mapped_column(String(24))
    retention_hours: Mapped[int] = mapped_column(Integer)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class TranscriptionJob(Base):
    __tablename__ = "transcription_jobs"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        _owner_key("transcription_jobs"),
        CheckConstraint(_in("status", JOB_STATUSES), name="status"),
        CheckConstraint("kind IN ('transcribe')", name="kind"),
        CheckConstraint(
            f"error_code IS NULL OR {_in('error_code', ERROR_CODES)}", name="error_code"
        ),
        CheckConstraint("attempts >= 0 AND max_attempts BETWEEN 1 AND 10", name="attempts"),
        CheckConstraint(
            "status <> 'LEASED' OR (lease_owner IS NOT NULL AND lease_token IS NOT NULL "
            "AND lease_until IS NOT NULL)",
            name="lease_complete",
        ),
        Index(
            "uq_transcription_jobs_active_recording",
            "recording_id",
            unique=True,
            postgresql_where=text(_in("status", ACTIVE_JOB_STATUSES)),
        ),
        Index("ix_transcription_jobs_due", "status", "next_attempt_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    recording_id: Mapped[UUID] = mapped_column(Uuid)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(12), default="transcribe")
    status: Mapped[str] = mapped_column(String(10), default="QUEUED")
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    max_attempts: Mapped[int] = mapped_column(SmallInteger, default=3)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_token: Mapped[UUID | None] = mapped_column(Uuid)
    lease_generation: Mapped[int] = mapped_column(Integer, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    error_code: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TranscriptSegmentRow(Base):
    __tablename__ = "transcript_segments"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        _owner_key("transcript_segments"),
        UniqueConstraint("recording_id", "idx", name="uq_transcript_segments_position"),
        UniqueConstraint("id", "recording_id", name="uq_transcript_segments_recording_key"),
        CheckConstraint("0 <= start_ms AND start_ms <= end_ms", name="timecodes"),
        CheckConstraint("char_length(text) <= 4000", name="text_length"),
        CheckConstraint("confidence IS NULL OR confidence BETWEEN 0 AND 1", name="confidence"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    recording_id: Mapped[UUID] = mapped_column(Uuid)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    idx: Mapped[int] = mapped_column(Integer)
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    speaker_label: Mapped[str | None] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    original_text: Mapped[str | None] = mapped_column(Text)  # engine output kept on first edit
    confidence: Mapped[float | None] = mapped_column(Float)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MeetingSpeaker(Base):
    __tablename__ = "meeting_speakers"
    __table_args__ = (_owner_key("meeting_speakers"),)

    recording_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    label: Mapped[str] = mapped_column(String(8), primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    display_name: Mapped[str | None] = mapped_column(String(120))
    speaking_ms: Mapped[int] = mapped_column(Integer, default=0)


class MeetingMinutesRow(Base):
    __tablename__ = "meeting_minutes"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        _owner_key("meeting_minutes"),
        CheckConstraint(f"schema_version = {MINUTES_SCHEMA_VERSION}", name="schema_version"),
        CheckConstraint(_in("summary_origin", ITEM_ORIGINS), name="summary_origin"),
    )

    recording_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    schema_version: Mapped[int] = mapped_column(SmallInteger, default=MINUTES_SCHEMA_VERSION)
    summary: Mapped[str] = mapped_column(Text, default="")
    summary_origin: Mapped[str] = mapped_column(String(4), default="ai")
    open_questions: Mapped[list[str]] = mapped_column(JSONB, default=list)
    generated_by: Mapped[str] = mapped_column(String(64))
    transcript_revision: Mapped[int] = mapped_column(Integer)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MinutesItem(Base):
    """A decision or action item. `origin`: who wrote the text; `review_status`: the owner's
    verdict. AI items stay `proposed` until the owner confirms or rejects them."""

    __tablename__ = "minutes_items"
    # Server-side timestamps come back via RETURNING (async: no lazy load later).
    __mapper_args__ = {"eager_defaults": True}  # noqa: RUF012
    __table_args__ = (
        _owner_key("minutes_items"),
        UniqueConstraint("id", "recording_id", name="uq_minutes_items_recording_key"),
        CheckConstraint(_in("kind", ITEM_KINDS), name="kind"),
        CheckConstraint(_in("origin", ITEM_ORIGINS), name="origin"),
        CheckConstraint(_in("review_status", REVIEW_STATES), name="review_status"),
        CheckConstraint(
            "kind = 'action_item' OR (assignee IS NULL AND due_date IS NULL AND due_text IS NULL)",
            name="decision_fields",
        ),
        Index("ix_minutes_items_recording", "recording_id", "kind", "position"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    recording_id: Mapped[UUID] = mapped_column(Uuid)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    owner_id: Mapped[UUID] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(String(12))
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(String(500))
    assignee: Mapped[str | None] = mapped_column(String(120))
    due_date: Mapped[date | None] = mapped_column(Date)
    due_text: Mapped[str | None] = mapped_column(String(120))
    origin: Mapped[str] = mapped_column(String(4), default="ai")
    completed: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    review_status: Mapped[str] = mapped_column(String(10), default="proposed")
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class MinutesItemSource(Base):
    __tablename__ = "minutes_item_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["item_id", "recording_id"],
            ["minutes_items.id", "minutes_items.recording_id"],
            ondelete="CASCADE",
            name="fk_minutes_item_sources_item",
        ),
        ForeignKeyConstraint(
            ["segment_id", "recording_id"],
            ["transcript_segments.id", "transcript_segments.recording_id"],
            ondelete="CASCADE",
            name="fk_minutes_item_sources_segment",
        ),
        Index("ix_minutes_item_sources_segment", "segment_id"),
    )

    item_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    segment_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    recording_id: Mapped[UUID] = mapped_column(Uuid)


class MeetingAudioDeletion(Base):
    """Files to remove after the owning row is gone (hard delete, retention). Unlinking happens
    after commit; a failed unlink stays here and is retried by the maintenance sweep."""

    __tablename__ = "meeting_audio_deletions"

    storage_key: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    delete_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def as_dict(row: Any) -> dict[str, Any]:
    return {column.name: getattr(row, column.key) for column in row.__table__.columns}
