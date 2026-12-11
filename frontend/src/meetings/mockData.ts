// Synthetic DEMO data for the isolated RC8 prototype. Not a real meeting.
import type { CapabilitiesView, MinutesView, RecordingView, TranscriptView } from "./types";

export const demoCapabilities: CapabilitiesView = {
  enabled: true,
  provider: "mock",
  formats: ["wav", "mp3", "m4a", "ogg", "flac", "webm"],
  max_upload_mb: 200,
  max_duration_minutes: 180,
  diarization: true,
  audio_leaves_infrastructure: false,
  processor: null,
  audio_retention_hours: 0,
};

export const demoRecording: RecordingView = {
  recording_id: "00000000-0000-4000-8000-000000000008",
  title: "DEMO: еженедельное совещание",
  file_name: "demo-meeting.m4a",
  audio_format: "m4a",
  size_bytes: 1_200_000,
  duration_seconds: 66.5,
  meeting_at: "2026-12-10T10:00:00+05:00",
  status: "READY",
  stage: "DONE",
  progress_percent: 100,
  error: null,
  provider: "mock",
  audio_retained_until: null,
  created_at: "2026-12-10T10:30:00Z",
  updated_at: "2026-12-10T10:31:00Z",
};

export const demoTranscript: TranscriptView = {
  recording_id: demoRecording.recording_id,
  language: "ru",
  duration_ms: 66_500,
  diarized: true,
  speakers: [
    { label: "S1", display_name: null, speaking_seconds: 30.5 },
    { label: "S2", display_name: null, speaking_seconds: 14.3 },
    { label: "S3", display_name: null, speaking_seconds: 17.0 },
  ],
  segments: [
    { index: 0, start_ms: 0, end_ms: 6_500, speaker: "S1", text: "Коллеги, начинаем еженедельное совещание по запуску продукта." },
    { index: 1, start_ms: 6_800, end_ms: 15_200, speaker: "S2", text: "По маркетингу всё готово, ждём финальные цены от финансов." },
    { index: 2, start_ms: 15_600, end_ms: 24_000, speaker: "S3", text: "Цены будут, но бюджет на рекламу нужно сократить на десять процентов." },
    { index: 3, start_ms: 24_300, end_ms: 31_000, speaker: "S1", text: "Решение: запуск переносим на 15 декабря, бюджет сокращаем на 10%." },
    { index: 4, start_ms: 31_400, end_ms: 39_800, speaker: "S1", text: "Поручение: Мария, подготовь обновлённый медиаплан до 12.12." },
    { index: 5, start_ms: 40_100, end_ms: 46_000, speaker: "S2", text: "Принято, медиаплан будет до двенадцатого." },
    { index: 6, start_ms: 46_300, end_ms: 54_900, speaker: "S3", text: "Нужно согласовать цены с отделом продаж как можно скорее." },
    { index: 7, start_ms: 55_200, end_ms: 62_000, speaker: "S1", text: "Вопрос: нужен ли пресс-релиз до запуска? Обсудим в следующий раз." },
  ],
  next_cursor: null,
};

export const demoMinutes: MinutesView = {
  recording_id: demoRecording.recording_id,
  summary: "Встреча 3 участников, 1 мин: решений 1, поручений 2, открытых вопросов 1.",
  decisions: [{ text: "запуск переносим на 15 декабря, бюджет сокращаем на 10%.", source_segments: [3] }],
  action_items: [
    {
      text: "подготовь обновлённый медиаплан до 12.12.",
      assignee: "Мария",
      due_date: "2026-12-12",
      due_text: "до 12.12",
      source_segments: [4],
    },
    {
      text: "согласовать цены с отделом продаж как можно скорее.",
      assignee: null,
      due_date: null,
      due_text: null,
      source_segments: [6],
    },
  ],
  open_questions: ["нужен ли пресс-релиз до запуска? Обсудим в следующий раз."],
  generated_by: "mock-rules",
  generated_at: "2026-12-10T10:31:00Z",
  meeting_date: "2026-12-10",
};
