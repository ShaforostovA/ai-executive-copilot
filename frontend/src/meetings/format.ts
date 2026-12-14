import type {
  AudioFormat,
  CapabilitiesView,
  ItemView,
  ProcessingStage,
  RecordingStatus,
  RecordingView,
  SpeakerView,
} from "./types";

const EXTENSIONS: Record<string, AudioFormat> = {
  wav: "wav",
  mp3: "mp3",
  m4a: "m4a",
  mp4: "m4a",
  aac: "m4a",
  ogg: "ogg",
  oga: "ogg",
  opus: "ogg",
  flac: "flac",
  webm: "webm",
};

/** Client-side pre-check only; the server validates the content again. */
export function validateRecordingFile(file: File, capabilities: CapabilitiesView): string | null {
  if (file.size === 0) return "Файл пустой.";
  if (file.size > capabilities.max_upload_mb * 1024 * 1024) {
    return `Файл больше ${capabilities.max_upload_mb} МБ.`;
  }
  const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
  const format = EXTENSIONS[extension];
  if (!format || !capabilities.formats.includes(format)) {
    return "Формат не поддерживается. Подходят: " + capabilities.formats.join(", ").toUpperCase() + ".";
  }
  return null;
}

export function formatTimestamp(ms: number): string {
  const total = Math.floor(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  const pad = (value: number) => String(value).padStart(2, "0");
  return hours > 0 ? `${hours}:${pad(minutes)}:${pad(seconds)}` : `${pad(minutes)}:${pad(seconds)}`;
}

export function speakerName(label: string | null, speakers: SpeakerView[]): string {
  if (!label) return "Участник не определен";
  const speaker = speakers.find((item) => item.label === label);
  return speaker?.display_name || `Спикер ${label.replace(/^S/, "")}`;
}

/** Never invent: an assignee or deadline that was not said stays explicitly "не назван". */
export function assigneeLabel(item: Pick<ItemView, "assignee">): string {
  return item.assignee ?? "не назван";
}

export function dueLabel(item: Pick<ItemView, "due_date" | "due_text">): string {
  if (item.due_date) {
    const [year, month, day] = item.due_date.split("-");
    const date = `${day}.${month}.${year}`;
    return item.due_text ? `${date} («${item.due_text}»)` : date;
  }
  return item.due_text ? `«${item.due_text}», дата не определена` : "не назван";
}

export const STAGE_LABELS: Record<ProcessingStage, string> = {
  QUEUED: "В очереди",
  PROBING: "Проверка файла",
  TRANSCODING: "Подготовка аудио",
  TRANSCRIBING: "Распознавание речи",
  DIARIZING: "Разделение по участникам",
  EXTRACTING_MINUTES: "Составление протокола",
  DONE: "Готово",
};

export const STATUS_LABELS: Record<RecordingStatus, string> = {
  UPLOADING: "Ожидает файл",
  UPLOADED: "В очереди",
  PROCESSING: "Обработка",
  ANALYZING: "Составление протокола",
  READY: "Готово",
  FAILED: "Ошибка",
  CANCELLED: "Отменено",
};

const ERROR_LABELS: Record<string, string> = {
  unsupported_format: "формат файла не поддерживается",
  too_long: "запись длиннее допустимого",
  no_audio: "в файле нет звука",
  media_timeout: "файл не удалось обработать за отведенное время",
  engine_unavailable: "распознавание временно недоступно",
  insufficient_storage: "на сервере не хватает места",
  timeout: "превышено время обработки",
  worker_crashed: "обработка прерывалась несколько раз",
  consent_mismatch: "изменился обработчик, на который давалось согласие",
  audio_missing: "аудиофайл не найден",
  ai_limit: "исчерпан лимит анализа",
  unknown: "неизвестная ошибка",
};

export function errorLabel(code: string | null): string {
  return code ? (ERROR_LABELS[code] ?? code) : "неизвестная ошибка";
}

export function isActive(recording: Pick<RecordingView, "status">): boolean {
  return ["UPLOADING", "UPLOADED", "PROCESSING", "ANALYZING"].includes(recording.status);
}

export function formatDateTime(value: string | null): string {
  if (!value) return "—";
  return new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

export function retentionLabel(recording: RecordingView): string {
  if (!recording.audio_available) return "Аудио удалено";
  if (!recording.audio_retained_until) return "Аудио хранится до окончания обработки";
  return `Аудио хранится до ${formatDateTime(recording.audio_retained_until)}`;
}

/** Local date+time input ("2026-12-14T10:00") → ISO string with the browser's UTC offset. */
export function localInputToIso(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const pad = (n: number) => String(Math.floor(Math.abs(n))).padStart(2, "0");
  return `${value.length === 16 ? `${value}:00` : value}${sign}${pad(offset / 60)}:${pad(offset % 60)}`;
}

export function browserTimezone(): string | null {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || null;
  } catch {
    return null;
  }
}
