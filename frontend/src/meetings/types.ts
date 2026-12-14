// RC8 meeting transcription types — mirror backend/src/copilot_api/transcription/schemas.py
// (proposed contract docs/MEETING_TRANSCRIPTION_API_CONTRACT.md; no backend routes yet).

export type AudioFormat = "wav" | "mp3" | "m4a" | "ogg" | "flac" | "webm";
export type RecordingStatus = "UPLOADED" | "PROCESSING" | "ANALYZING" | "READY" | "FAILED" | "CANCELLED";
export type ProcessingStage =
  | "QUEUED"
  | "PROBING"
  | "TRANSCODING"
  | "TRANSCRIBING"
  | "DIARIZING"
  | "EXTRACTING_MINUTES"
  | "DONE";

export interface CapabilitiesView {
  enabled: boolean;
  provider: string;
  formats: AudioFormat[];
  max_upload_mb: number;
  max_duration_minutes: number;
  diarization: boolean;
  audio_leaves_infrastructure: boolean;
  processor: string | null;
  audio_retention_hours: number;
}

export interface RecordingView {
  recording_id: string;
  title: string;
  file_name: string;
  audio_format: AudioFormat;
  size_bytes: number;
  duration_seconds: number | null;
  meeting_at: string | null;
  status: RecordingStatus;
  stage: ProcessingStage;
  progress_percent: number;
  error: string | null;
  provider: string;
  audio_retained_until: string | null;
  created_at: string;
  updated_at: string;
}

export interface SpeakerView {
  label: string;
  display_name: string | null;
  speaking_seconds: number;
}

export interface SegmentView {
  index: number;
  start_ms: number;
  end_ms: number;
  speaker: string | null;
  text: string;
}

export interface TranscriptView {
  recording_id: string;
  language: string;
  duration_ms: number;
  diarized: boolean;
  speakers: SpeakerView[];
  segments: SegmentView[];
  next_cursor: number | null;
}

export interface Decision {
  text: string;
  source_segments: number[];
}

export interface ActionItem {
  text: string;
  assignee: string | null;
  due_date: string | null;
  due_text: string | null;
  source_segments: number[];
}

export interface MinutesView {
  recording_id: string;
  summary: string;
  decisions: Decision[];
  action_items: ActionItem[];
  open_questions: string[];
  generated_by: string;
  generated_at: string;
  meeting_date: string | null;
}

export interface RecordingDraft {
  file: File;
  title: string;
  meetingDate: string | null;
  consentConfirmed: true;
}
