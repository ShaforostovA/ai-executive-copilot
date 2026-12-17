import { ApiError, NETWORK_ERROR_STATUS, postJson, request } from "../lib/api";
import type {
  CapabilitiesView,
  DashboardActionItem,
  ItemChanges,
  ItemKind,
  MinutesView,
  RecordingCreated,
  RecordingDraft,
  RecordingList,
  RecordingView,
  SegmentView,
  SpeakerView,
  TranscriptView,
} from "./types";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";
const BASE = "/api/v1/meetings";

function recordingPath(id: string, suffix = ""): string {
  return `${BASE}/recordings/${encodeURIComponent(id)}${suffix}`;
}

function sendJson<T>(method: "PUT" | "POST" | "DELETE", path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export interface UploadHandle {
  promise: Promise<RecordingView>;
  abort: () => void;
}

/**
 * Raw-body PUT with upload progress (fetch has none). The browser adds Origin and the session
 * cookie; the file itself never goes into errors or logs.
 */
export function uploadContent(
  uploadUrl: string,
  file: File,
  onProgress: (fraction: number) => void,
): UploadHandle {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<RecordingView>((resolve, reject) => {
    xhr.open("PUT", `${API_BASE_URL}${uploadUrl}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("Accept", "application/json");
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    };
    xhr.onerror = () => reject(new ApiError("Нет соединения с сервером.", NETWORK_ERROR_STATUS, "network_error"));
    xhr.onabort = () => reject(new ApiError("Загрузка отменена.", NETWORK_ERROR_STATUS, "aborted"));
    xhr.onload = () => {
      let payload: unknown;
      try {
        payload = JSON.parse(xhr.responseText);
      } catch {
        payload = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(payload as RecordingView);
        return;
      }
      const error = (payload as { error?: { message?: string; code?: string; request_id?: string } })?.error;
      reject(
        new ApiError(
          error?.message ?? "Не удалось загрузить файл.",
          xhr.status,
          error?.code ?? "http_error",
          error?.request_id,
        ),
      );
    };
    xhr.send(file);
  });
  return { promise, abort: () => xhr.abort() };
}

export const meetingsApi = {
  capabilities: () => request<CapabilitiesView>(`${BASE}/capabilities`),
  actionItems: () => request<DashboardActionItem[]>(`${BASE}/action-items`),
  list: (cursor?: string | null) =>
    request<RecordingList>(`${BASE}/recordings${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`),
  get: (id: string) => request<RecordingView>(recordingPath(id)),
  create: (draft: RecordingDraft) =>
    postJson<RecordingCreated>(`${BASE}/recordings`, {
      title: draft.title,
      file_name: draft.file.name,
      size_bytes: draft.file.size,
      meeting_at: draft.meetingAt,
      meeting_timezone: draft.meetingTimezone,
      consent_confirmed: true,
      consent_text_version: draft.consentTextVersion,
      retention_policy: draft.retentionPolicy,
      retention_hours: draft.retentionPolicy === "custom" ? draft.retentionHours : null,
    }),
  cancel: (id: string) => sendJson<RecordingView>("POST", recordingPath(id, "/cancel")),
  retry: (id: string) => sendJson<RecordingView>("POST", recordingPath(id, "/retry")),
  retranscribe: (id: string) => sendJson<RecordingView>("POST", recordingPath(id, "/retranscribe")),
  remove: (id: string) => sendJson<void>("DELETE", recordingPath(id)),
  removeAudio: (id: string) => sendJson<RecordingView>("DELETE", recordingPath(id, "/audio")),
  audioUrl: (id: string) => `${API_BASE_URL}${recordingPath(id, "/audio")}`,
  exportUrl: (id: string, format: "md" | "txt") => `${API_BASE_URL}${recordingPath(id, `/export?format=${format}`)}`,
  transcript: (id: string, cursor = -1) =>
    request<TranscriptView>(recordingPath(id, `/transcript?cursor=${cursor}&limit=500`)),
  editSegment: (id: string, segmentId: string, text: string) =>
    sendJson<SegmentView>("PUT", recordingPath(id, `/segments/${encodeURIComponent(segmentId)}`), { text }),
  renameSpeakers: (id: string, names: Record<string, string | null>) =>
    sendJson<SpeakerView[]>("PUT", recordingPath(id, "/speakers"), { names }),
  minutes: (id: string) => request<MinutesView>(recordingPath(id, "/minutes")),
  editSummary: (id: string, summary: string) =>
    sendJson<MinutesView>("PUT", recordingPath(id, "/minutes/summary"), { summary }),
  addItem: (id: string, kind: ItemKind, changes: ItemChanges) =>
    sendJson<MinutesView>("POST", recordingPath(id, "/minutes/items"), {
      kind,
      ...changes,
      source_segment_ids: changes.source_segment_ids ?? [],
    }),
  editItem: (id: string, itemId: string, changes: ItemChanges) =>
    sendJson<MinutesView>("PUT", recordingPath(id, `/minutes/items/${encodeURIComponent(itemId)}`), changes),
  reviewItem: (id: string, itemId: string, verdict: "confirm" | "reject" | "reopen" | "complete" | "restore") =>
    sendJson<MinutesView>("POST", recordingPath(id, `/minutes/items/${encodeURIComponent(itemId)}/${verdict}`)),
  deleteItem: (id: string, itemId: string) =>
    sendJson<MinutesView>("DELETE", recordingPath(id, `/minutes/items/${encodeURIComponent(itemId)}`)),
  regenerate: (id: string) => sendJson<MinutesView>("POST", recordingPath(id, "/minutes/regenerate")),
};

/** Load every transcript page (long meetings are paged by segment index). */
export async function loadFullTranscript(id: string): Promise<TranscriptView> {
  let page = await meetingsApi.transcript(id);
  const segments = [...page.segments];
  while (page.next_cursor !== null) {
    page = await meetingsApi.transcript(id, page.next_cursor);
    segments.push(...page.segments);
  }
  return { ...page, segments, next_cursor: null };
}
