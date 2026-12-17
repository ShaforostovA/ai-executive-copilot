// RC8.2 meeting transcription types — mirror backend/src/copilot_api/transcription/api_schemas.py
// (contract: docs/MEETING_TRANSCRIPTION_API_CONTRACT.md).

export type AudioFormat = "wav" | "mp3" | "m4a" | "ogg" | "flac" | "webm";
export type RecordingStatus =
  | "UPLOADING"
  | "UPLOADED"
  | "PROCESSING"
  | "ANALYZING"
  | "READY"
  | "FAILED"
  | "CANCELLED";
export type ProcessingStage =
  | "QUEUED"
  | "PROBING"
  | "TRANSCODING"
  | "TRANSCRIBING"
  | "DIARIZING"
  | "EXTRACTING_MINUTES"
  | "DONE";
export type RetentionPolicy = "delete_after_processing" | "keep_for_playback" | "custom";
export type ItemKind = "decision" | "action_item";
export type ItemOrigin = "ai" | "user";
export type ReviewStatus = "proposed" | "confirmed" | "rejected";

export interface RetentionOption {
  policy: RetentionPolicy;
  hours: number | null;
  label: string;
}

export interface CapabilitiesView {
  enabled: boolean;
  provider: string;
  mock_transcription: boolean;
  minutes_extractor: "mock" | "none" | "gigachat";
  formats: AudioFormat[];
  max_upload_mb: number;
  max_duration_minutes: number;
  diarization: boolean;
  audio_leaves_infrastructure: boolean;
  processor: string | null;
  consent_text_version: string;
  retention_options: RetentionOption[];
  default_retention_policy: RetentionPolicy;
  max_retention_hours: number;
  failed_audio_retention_hours: number;
  owner_quota_mb: number;
  used_storage_mb: number | null;
}

export interface RecordingView {
  recording_id: string;
  title: string;
  file_name: string;
  audio_format: string;
  size_bytes: number;
  duration_seconds: number | null;
  meeting_at: string | null;
  meeting_timezone: string | null;
  language: string;
  status: RecordingStatus;
  stage: ProcessingStage;
  progress_percent: number;
  error: string | null;
  provider: string;
  transcript_provider: string | null;
  transcript_model: string | null;
  mock_transcript: boolean;
  transcript_revision: number;
  warnings: string[];
  audio_available: boolean;
  audio_retained_until: string | null;
  retention_policy: RetentionPolicy;
  retention_hours: number;
  can_cancel: boolean;
  can_retry: boolean;
  can_retranscribe: boolean;
  created_at: string;
  updated_at: string;
  ready_at: string | null;
}

export interface RecordingCreated {
  recording: RecordingView;
  upload_url: string;
}

export interface RecordingList {
  items: RecordingView[];
  next_cursor: string | null;
}

export interface SpeakerView {
  label: string;
  display_name: string | null;
  speaking_seconds: number;
}

export interface SegmentView {
  segment_id: string;
  index: number;
  start_ms: number;
  end_ms: number;
  speaker: string | null;
  text: string;
  edited: boolean;
  original_text: string | null;
  confidence: number | null;
}

export interface TranscriptView {
  recording_id: string;
  revision: number;
  language: string;
  duration_ms: number | null;
  provider: string | null;
  model: string | null;
  mock_transcript: boolean;
  speakers: SpeakerView[];
  segments: SegmentView[];
  next_cursor: number | null;
}

export interface SourceView {
  segment_id: string;
  index: number;
  start_ms: number;
}

export interface ItemView {
  item_id: string;
  kind: ItemKind;
  text: string;
  assignee: string | null;
  due_date: string | null;
  due_text: string | null;
  origin: ItemOrigin;
  review_status: ReviewStatus;
  completed?: boolean;
  edited: boolean;
  needs_review: boolean;
  sources: SourceView[];
}

export interface DashboardActionItem {
  item_id: string;
  recording_id: string;
  recording_title: string;
  text: string;
  assignee: string | null;
  due_date: string | null;
  due_text: string | null;
  origin: ItemOrigin;
  review_status: "proposed" | "confirmed";
  mock_transcript: boolean;
  updated_at: string;
}

export interface MinutesView {
  recording_id: string;
  schema_version: number;
  summary: string;
  summary_origin: ItemOrigin;
  open_questions: string[];
  generated_by: string;
  generated_at: string;
  transcript_revision: number;
  stale: boolean;
  warnings: string[];
  decisions: ItemView[];
  action_items: ItemView[];
}

export interface RecordingDraft {
  file: File;
  title: string;
  meetingAt: string | null; // ISO with offset
  meetingTimezone: string | null; // IANA, from the browser
  retentionPolicy: RetentionPolicy;
  retentionHours: number | null;
  consentTextVersion: string;
}

export interface ItemChanges {
  text?: string;
  assignee?: string | null;
  due_date?: string | null;
  due_text?: string | null;
  source_segment_ids?: string[];
}
