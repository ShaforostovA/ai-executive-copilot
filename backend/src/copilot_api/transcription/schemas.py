"""API schemas for docs/MEETING_TRANSCRIPTION_API_CONTRACT.md (proposed, not routed yet)."""

from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from copilot_api.transcription.audio import AudioFormat
from copilot_api.transcription.minutes import ActionItem, Decision


class RecordingStatus(StrEnum):
    UPLOADED = "UPLOADED"  # stored, waiting for the worker
    PROCESSING = "PROCESSING"  # transcoding / transcription / speaker separation
    ANALYZING = "ANALYZING"  # minutes extraction (GigaChat)
    READY = "READY"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ProcessingStage(StrEnum):
    QUEUED = "QUEUED"
    PROBING = "PROBING"
    TRANSCODING = "TRANSCODING"
    TRANSCRIBING = "TRANSCRIBING"
    DIARIZING = "DIARIZING"
    EXTRACTING_MINUTES = "EXTRACTING_MINUTES"
    DONE = "DONE"


class RecordingError(StrEnum):
    UNSUPPORTED_FORMAT = "unsupported_format"
    TOO_LONG = "too_long"
    NO_AUDIO = "no_audio"
    ENGINE_UNAVAILABLE = "engine_unavailable"
    AI_LIMIT = "ai_limit"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class RecordingCreate(BaseModel):
    """Multipart form fields sent together with the `file` part."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    meeting_at: AwareDatetime | None = None
    language: str = Field(default="ru", pattern="^(ru|en)$")
    diarize: bool = True
    expected_speakers: int | None = Field(default=None, ge=1, le=20)
    calendar_event_id: UUID | None = None  # link to an RC4 occurrence, optional
    consent_confirmed: Literal[True]  # participants informed and agreed; false → 422


class RecordingView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_id: UUID
    title: str
    file_name: str
    audio_format: AudioFormat
    size_bytes: int
    duration_seconds: float | None
    meeting_at: AwareDatetime | None
    status: RecordingStatus
    stage: ProcessingStage
    progress_percent: int = Field(ge=0, le=100)
    error: RecordingError | None
    provider: str
    audio_retained_until: AwareDatetime | None  # null when audio is already deleted
    created_at: AwareDatetime
    updated_at: AwareDatetime


class SpeakerView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(pattern=r"^S\d{1,2}$")
    display_name: str | None = Field(default=None, max_length=80)  # set manually by the owner
    speaking_seconds: float


class SegmentView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int
    start_ms: int
    end_ms: int
    speaker: str | None
    text: str


class TranscriptView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_id: UUID
    language: str
    duration_ms: int
    diarized: bool
    speakers: list[SpeakerView]
    segments: list[SegmentView]
    next_cursor: int | None = None  # long transcripts are paged by segment index


class SpeakerRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: dict[str, str | None] = Field(max_length=20)  # {"S1": "Анна", "S2": null}


class MinutesView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recording_id: UUID
    summary: str
    decisions: list[Decision]
    action_items: list[ActionItem]
    open_questions: list[str]
    generated_by: str
    generated_at: datetime
    meeting_date: date | None


class CapabilitiesView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    provider: str
    formats: list[AudioFormat]
    max_upload_mb: int
    max_duration_minutes: int
    diarization: bool
    audio_leaves_infrastructure: bool
    processor: str | None  # third party receiving audio, shown in the consent text
    audio_retention_hours: int
