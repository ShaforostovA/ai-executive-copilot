"""Request/response models of `/api/v1/meetings` (RC8.2 contract:
docs/MEETING_TRANSCRIPTION_API_CONTRACT.md). Every response model forbids extra fields."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

RetentionPolicy = Literal["delete_after_processing", "keep_for_playback", "custom"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RetentionOption(_Model):
    policy: RetentionPolicy
    hours: int | None  # null: chosen by the user (custom, 1..max_retention_hours)
    label: str


class CapabilitiesView(_Model):
    enabled: bool
    provider: str
    mock_transcription: bool  # results are synthetic: never present them as real speech
    minutes_extractor: Literal["mock", "none", "gigachat"]
    formats: list[str]
    max_upload_mb: int
    max_duration_minutes: int
    diarization: bool
    audio_leaves_infrastructure: bool
    processor: str | None
    consent_text_version: str
    retention_options: list[RetentionOption]
    default_retention_policy: RetentionPolicy
    max_retention_hours: int
    failed_audio_retention_hours: int
    owner_quota_mb: int
    used_storage_mb: float | None


class RecordingCreate(_Model):
    title: str = Field(min_length=1, max_length=200)
    file_name: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)
    meeting_at: AwareDatetime | None = None
    meeting_timezone: str | None = Field(default=None, max_length=64)
    language: Literal["ru", "en"] = "ru"
    diarize: bool = True
    expected_speakers: int | None = Field(default=None, ge=1, le=20)
    consent_confirmed: Literal[True]
    consent_text_version: str = Field(min_length=1, max_length=32)
    retention_policy: RetentionPolicy = "delete_after_processing"
    retention_hours: int | None = Field(default=None, ge=1, le=720)

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Title must not be empty.")
        return value


class RecordingView(_Model):
    recording_id: UUID
    title: str
    file_name: str
    audio_format: str
    size_bytes: int
    duration_seconds: float | None
    meeting_at: datetime | None
    meeting_timezone: str | None
    language: str
    status: str
    stage: str
    progress_percent: int
    error: str | None
    provider: str
    transcript_provider: str | None
    transcript_model: str | None
    mock_transcript: bool
    transcript_revision: int
    warnings: list[str]
    audio_available: bool
    audio_retained_until: datetime | None
    retention_policy: RetentionPolicy
    retention_hours: int
    can_cancel: bool
    can_retry: bool
    can_retranscribe: bool
    created_at: datetime
    updated_at: datetime
    ready_at: datetime | None


class RecordingCreated(_Model):
    recording: RecordingView
    upload_url: str


class RecordingList(_Model):
    items: list[RecordingView]
    next_cursor: str | None


class SpeakerView(_Model):
    label: str
    display_name: str | None
    speaking_seconds: float


class SegmentView(_Model):
    segment_id: UUID
    index: int
    start_ms: int
    end_ms: int
    speaker: str | None
    text: str
    edited: bool
    original_text: str | None
    confidence: float | None


class TranscriptView(_Model):
    recording_id: UUID
    revision: int
    language: str
    duration_ms: int | None
    provider: str | None
    model: str | None
    mock_transcript: bool
    speakers: list[SpeakerView]
    segments: list[SegmentView]
    next_cursor: int | None


class SegmentEdit(_Model):
    text: str = Field(min_length=1, max_length=4000)


class SpeakerRename(_Model):
    names: dict[str, str | None] = Field(max_length=20)

    @field_validator("names")
    @classmethod
    def _labels(cls, value: dict[str, str | None]) -> dict[str, str | None]:
        for label, name in value.items():
            if not label.startswith("S") or not label[1:].isdigit() or len(label) > 3:
                raise ValueError("Speaker labels look like S1, S2, …")
            if name is not None and len(name) > 120:
                raise ValueError("A speaker name is at most 120 characters.")
        return value


class SourceView(_Model):
    segment_id: UUID
    index: int
    start_ms: int


class ItemView(_Model):
    completed: bool = False
    item_id: UUID
    kind: Literal["decision", "action_item"]
    text: str
    assignee: str | None
    due_date: date | None
    due_text: str | None
    origin: Literal["ai", "user"]
    review_status: Literal["proposed", "confirmed", "rejected"]
    edited: bool
    needs_review: bool
    sources: list[SourceView]


class DashboardActionItem(_Model):
    item_id: UUID
    recording_id: UUID
    recording_title: str
    text: str
    assignee: str | None
    due_date: date | None
    due_text: str | None
    origin: Literal["ai", "user"]
    review_status: Literal["proposed", "confirmed"]
    mock_transcript: bool
    updated_at: datetime


class MinutesView(_Model):
    recording_id: UUID
    schema_version: int
    summary: str
    summary_origin: Literal["ai", "user"]
    open_questions: list[str]
    generated_by: str
    generated_at: datetime
    transcript_revision: int
    stale: bool  # the transcript was replaced after these minutes were generated
    warnings: list[str]
    decisions: list[ItemView]
    action_items: list[ItemView]


class SummaryEdit(_Model):
    summary: str = Field(max_length=2000)


class ItemCreate(_Model):
    kind: Literal["decision", "action_item"]
    text: str = Field(min_length=1, max_length=500)
    assignee: str | None = Field(default=None, max_length=120)
    due_date: date | None = None
    due_text: str | None = Field(default=None, max_length=120)
    source_segment_ids: list[UUID] = Field(default_factory=list, max_length=20)


class ItemEdit(_Model):
    text: str | None = Field(default=None, min_length=1, max_length=500)
    assignee: str | None = Field(default=None, max_length=120)
    due_date: date | None = None
    due_text: str | None = Field(default=None, max_length=120)
    source_segment_ids: list[UUID] | None = Field(default=None, max_length=20)
