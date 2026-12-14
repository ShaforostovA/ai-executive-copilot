"""RC8.2 meeting transcription: recordings, consent, job queue, transcript, speakers, minutes.

Parent: `20261210_0004` (RC4+RC5 single head, confirmed by Kimi in Issue #13). The next RC6
revision (`rc6_20261214_0001`, semantic indexing outbox) follows this one; no parallel heads.
Existing tables are not modified. Models: `copilot_api.transcription.models`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "rc8_20261214_0001"
down_revision: str | None = "20261210_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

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
RETENTION = ("delete_after_processing", "keep_for_playback", "custom")


def _in(column: str, values: Sequence[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ck(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _now(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=nullable
    )


def _child_owner(table: str) -> list[sa.Column | sa.ForeignKeyConstraint]:
    return [
        sa.Column("recording_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["recording_id", "organization_id", "owner_id"],
            [
                "meeting_recordings.id",
                "meeting_recordings.organization_id",
                "meeting_recordings.owner_id",
            ],
            ondelete="CASCADE",
            name=op.f(f"fk_{table}_recording_owner"),
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "meeting_recordings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("file_name", sa.String(120), nullable=False),
        sa.Column("audio_format", sa.String(8), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_key", sa.Uuid(), nullable=False),
        sa.Column("audio_status", sa.String(10), nullable=False),
        sa.Column("audio_delete_after", sa.DateTime(timezone=True)),
        sa.Column("retention_policy", sa.String(24), nullable=False),
        sa.Column("retention_hours", sa.Integer(), nullable=False),
        sa.Column("upload_token", sa.Uuid()),
        sa.Column("upload_started_at", sa.DateTime(timezone=True)),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("language", sa.String(5), nullable=False),
        sa.Column("diarize", sa.Boolean(), nullable=False),
        sa.Column("expected_speakers", sa.SmallInteger()),
        sa.Column("meeting_at", sa.DateTime(timezone=True)),
        sa.Column("meeting_timezone", sa.String(64)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("progress_percent", sa.SmallInteger(), nullable=False),
        sa.Column("error_code", sa.String(32)),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("transcript_provider", sa.String(32)),
        sa.Column("transcript_model", sa.String(64)),
        sa.Column("transcript_revision", sa.Integer(), nullable=False),
        sa.Column("warnings", postgresql.JSONB(), nullable=False),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("ready_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meeting_recordings")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
            name=op.f("fk_meeting_recordings_organization_id_organizations"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            ondelete="CASCADE",
            name=op.f("fk_meeting_recordings_owner_id_users"),
        ),
        sa.UniqueConstraint(
            "id", "organization_id", "owner_id", name=op.f("uq_meeting_recordings_owner_key")
        ),
        sa.UniqueConstraint("storage_key", name=op.f("uq_meeting_recordings_storage_key")),
        _ck("meeting_recordings", "status", _in("status", RECORDING_STATUSES)),
        _ck("meeting_recordings", "stage", _in("stage", STAGES)),
        _ck("meeting_recordings", "audio_format", _in("audio_format", AUDIO_FORMATS)),
        _ck(
            "meeting_recordings",
            "audio_status",
            _in("audio_status", ("pending", "present", "deleted")),
        ),
        _ck("meeting_recordings", "retention_policy", _in("retention_policy", RETENTION)),
        _ck(
            "meeting_recordings",
            "error_code",
            f"error_code IS NULL OR {_in('error_code', ERROR_CODES)}",
        ),
        _ck("meeting_recordings", "language", "language IN ('ru', 'en')"),
        _ck("meeting_recordings", "size_positive", "size_bytes > 0"),
        _ck("meeting_recordings", "progress", "progress_percent BETWEEN 0 AND 100"),
        _ck("meeting_recordings", "retention_hours", "retention_hours BETWEEN 0 AND 720"),
        _ck(
            "meeting_recordings",
            "expected_speakers",
            "expected_speakers IS NULL OR expected_speakers BETWEEN 1 AND 20",
        ),
        _ck("meeting_recordings", "duration", "duration_ms IS NULL OR duration_ms >= 0"),
    )
    op.create_index(
        "ix_meeting_recordings_owner_created",
        "meeting_recordings",
        ["organization_id", "owner_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_meeting_recordings_audio_expiry",
        "meeting_recordings",
        ["audio_status", "audio_delete_after"],
    )

    op.create_table(
        "recording_consents",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_child_owner("recording_consents"),
        sa.Column("consent_text_version", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("audio_leaves_infrastructure", sa.Boolean(), nullable=False),
        sa.Column("processor", sa.String(200)),
        sa.Column("retention_policy", sa.String(24), nullable=False),
        sa.Column("retention_hours", sa.Integer(), nullable=False),
        _now("confirmed_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recording_consents")),
        sa.UniqueConstraint("recording_id", name=op.f("uq_recording_consents_recording")),
        _ck("recording_consents", "retention_policy", _in("retention_policy", RETENTION)),
    )

    op.create_table(
        "transcription_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_child_owner("transcription_jobs"),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.SmallInteger(), nullable=False),
        sa.Column("max_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("lease_owner", sa.String(64)),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("lease_generation", sa.Integer(), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        _now("next_attempt_at"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(32)),
        _now("created_at"),
        _now("updated_at"),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcription_jobs")),
        _ck("transcription_jobs", "status", _in("status", JOB_STATUSES)),
        _ck("transcription_jobs", "kind", "kind IN ('transcribe')"),
        _ck(
            "transcription_jobs",
            "error_code",
            f"error_code IS NULL OR {_in('error_code', ERROR_CODES)}",
        ),
        _ck("transcription_jobs", "attempts", "attempts >= 0 AND max_attempts BETWEEN 1 AND 10"),
        _ck(
            "transcription_jobs",
            "lease_complete",
            "status <> 'LEASED' OR (lease_owner IS NOT NULL AND lease_token IS NOT NULL "
            "AND lease_until IS NOT NULL)",
        ),
    )
    op.create_index(
        "uq_transcription_jobs_active_recording",
        "transcription_jobs",
        ["recording_id"],
        unique=True,
        postgresql_where=sa.text(_in("status", ("QUEUED", "LEASED", "RETRY"))),
    )
    op.create_index(
        "ix_transcription_jobs_due", "transcription_jobs", ["status", "next_attempt_at"]
    )

    op.create_table(
        "transcript_segments",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_child_owner("transcript_segments"),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("start_ms", sa.Integer(), nullable=False),
        sa.Column("end_ms", sa.Integer(), nullable=False),
        sa.Column("speaker_label", sa.String(8)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("original_text", sa.Text()),
        sa.Column("confidence", sa.Float()),
        sa.Column("edited_at", sa.DateTime(timezone=True)),
        _now("created_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transcript_segments")),
        sa.UniqueConstraint("recording_id", "idx", name=op.f("uq_transcript_segments_position")),
        sa.UniqueConstraint(
            "id", "recording_id", name=op.f("uq_transcript_segments_recording_key")
        ),
        _ck("transcript_segments", "timecodes", "0 <= start_ms AND start_ms <= end_ms"),
        _ck("transcript_segments", "text_length", "char_length(text) <= 4000"),
        _ck(
            "transcript_segments",
            "confidence",
            "confidence IS NULL OR confidence BETWEEN 0 AND 1",
        ),
    )

    op.create_table(
        "meeting_speakers",
        *_child_owner("meeting_speakers"),
        sa.Column("label", sa.String(8), nullable=False),
        sa.Column("display_name", sa.String(120)),
        sa.Column("speaking_ms", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("recording_id", "label", name=op.f("pk_meeting_speakers")),
    )

    op.create_table(
        "meeting_minutes",
        *_child_owner("meeting_minutes"),
        sa.Column("schema_version", sa.SmallInteger(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("summary_origin", sa.String(4), nullable=False),
        sa.Column("open_questions", postgresql.JSONB(), nullable=False),
        sa.Column("generated_by", sa.String(64), nullable=False),
        sa.Column("transcript_revision", sa.Integer(), nullable=False),
        sa.Column("warnings", postgresql.JSONB(), nullable=False),
        _now("generated_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("recording_id", name=op.f("pk_meeting_minutes")),
        _ck("meeting_minutes", "schema_version", "schema_version = 1"),
        _ck("meeting_minutes", "summary_origin", "summary_origin IN ('ai', 'user')"),
    )

    op.create_table(
        "minutes_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        *_child_owner("minutes_items"),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(500), nullable=False),
        sa.Column("assignee", sa.String(120)),
        sa.Column("due_date", sa.Date()),
        sa.Column("due_text", sa.String(120)),
        sa.Column("origin", sa.String(4), nullable=False),
        sa.Column("review_status", sa.String(10), nullable=False),
        sa.Column("edited", sa.Boolean(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        _now("created_at"),
        _now("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_minutes_items")),
        sa.UniqueConstraint("id", "recording_id", name=op.f("uq_minutes_items_recording_key")),
        _ck("minutes_items", "kind", "kind IN ('decision', 'action_item')"),
        _ck("minutes_items", "origin", "origin IN ('ai', 'user')"),
        _ck(
            "minutes_items",
            "review_status",
            "review_status IN ('proposed', 'confirmed', 'rejected')",
        ),
        _ck(
            "minutes_items",
            "decision_fields",
            "kind = 'action_item' OR (assignee IS NULL AND due_date IS NULL AND due_text IS NULL)",
        ),
    )
    op.create_index(
        "ix_minutes_items_recording", "minutes_items", ["recording_id", "kind", "position"]
    )

    op.create_table(
        "minutes_item_sources",
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("segment_id", sa.Uuid(), nullable=False),
        sa.Column("recording_id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("item_id", "segment_id", name=op.f("pk_minutes_item_sources")),
        sa.ForeignKeyConstraint(
            ["item_id", "recording_id"],
            ["minutes_items.id", "minutes_items.recording_id"],
            ondelete="CASCADE",
            name=op.f("fk_minutes_item_sources_item"),
        ),
        sa.ForeignKeyConstraint(
            ["segment_id", "recording_id"],
            ["transcript_segments.id", "transcript_segments.recording_id"],
            ondelete="CASCADE",
            name=op.f("fk_minutes_item_sources_segment"),
        ),
    )
    op.create_index("ix_minutes_item_sources_segment", "minutes_item_sources", ["segment_id"])

    op.create_table(
        "meeting_audio_deletions",
        sa.Column("storage_key", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        _now("delete_after"),
        _now("created_at"),
        sa.PrimaryKeyConstraint("storage_key", name=op.f("pk_meeting_audio_deletions")),
    )


def downgrade() -> None:
    # Rows only; audio files on the volume are left for the operator (documented in the runbook).
    op.drop_table("meeting_audio_deletions")
    op.drop_index("ix_minutes_item_sources_segment", table_name="minutes_item_sources")
    op.drop_table("minutes_item_sources")
    op.drop_index("ix_minutes_items_recording", table_name="minutes_items")
    op.drop_table("minutes_items")
    op.drop_table("meeting_minutes")
    op.drop_table("meeting_speakers")
    op.drop_table("transcript_segments")
    op.drop_index("ix_transcription_jobs_due", table_name="transcription_jobs")
    op.drop_index("uq_transcription_jobs_active_recording", table_name="transcription_jobs")
    op.drop_table("transcription_jobs")
    op.drop_table("recording_consents")
    op.drop_index("ix_meeting_recordings_audio_expiry", table_name="meeting_recordings")
    op.drop_index("ix_meeting_recordings_owner_created", table_name="meeting_recordings")
    op.drop_table("meeting_recordings")
