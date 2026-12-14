import type { ActionItem, AudioFormat, CapabilitiesView, ProcessingStage, SpeakerView } from "./types";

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
export function assigneeLabel(item: ActionItem): string {
  return item.assignee ?? "не назван";
}

export function dueLabel(item: ActionItem): string {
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
