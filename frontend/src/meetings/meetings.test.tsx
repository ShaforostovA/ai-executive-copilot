import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { meetingsApi } from "./api";
import { sourcePath } from "../lib/sourceLinks";
import { assigneeLabel, dueLabel, errorLabel, formatTimestamp, localInputToIso, speakerName, validateRecordingFile } from "./format";
import { MeetingDetailPage } from "./MeetingDetailPage";
import { MeetingsPage } from "./MeetingsPage";
import { RecordingUploadForm } from "./RecordingUploadForm";
import type { CapabilitiesView, ItemView, MinutesView, RecordingView, TranscriptView } from "./types";

vi.mock("./api", () => ({
  meetingsApi: {
    capabilities: vi.fn(),
    list: vi.fn(),
    get: vi.fn(),
    create: vi.fn(),
    cancel: vi.fn(),
    retry: vi.fn(),
    retranscribe: vi.fn(),
    remove: vi.fn(),
    removeAudio: vi.fn(),
    audioUrl: (id: string) => `/api/v1/meetings/recordings/${id}/audio`,
    exportUrl: (id: string, format: string) => `/api/v1/meetings/recordings/${id}/export?format=${format}`,
    transcript: vi.fn(),
    editSegment: vi.fn(),
    renameSpeakers: vi.fn(),
    minutes: vi.fn(),
    editSummary: vi.fn(),
    addItem: vi.fn(),
    editItem: vi.fn(),
    reviewItem: vi.fn(),
    deleteItem: vi.fn(),
    regenerate: vi.fn(),
  },
  loadFullTranscript: vi.fn(async (id: string) => (await import("./api")).meetingsApi.transcript(id)),
  uploadContent: vi.fn(),
}));

const api = vi.mocked(meetingsApi);

const capabilities: CapabilitiesView = {
  enabled: true,
  provider: "mock",
  mock_transcription: true,
  minutes_extractor: "mock" as const,
  formats: ["wav", "mp3", "m4a", "ogg", "flac", "webm"],
  max_upload_mb: 200,
  max_duration_minutes: 180,
  diarization: true,
  audio_leaves_infrastructure: false,
  processor: null,
  consent_text_version: "2026-12-14",
  retention_options: [
    { policy: "delete_after_processing", hours: 0, label: "Удалить аудио сразу после обработки" },
    { policy: "keep_for_playback", hours: 72, label: "Хранить 72 ч для прослушивания" },
    { policy: "custom", hours: null, label: "Свой срок хранения" },
  ],
  default_retention_policy: "delete_after_processing",
  max_retention_hours: 720,
  failed_audio_retention_hours: 72,
  owner_quota_mb: 2048,
  used_storage_mb: 1.5,
};

const recording: RecordingView = {
  recording_id: "rec-1",
  title: "Синтетическая планерка",
  file_name: "planerka.wav",
  audio_format: "wav",
  size_bytes: 1000,
  duration_seconds: 12,
  meeting_at: "2026-12-14T05:00:00Z",
  meeting_timezone: "Asia/Yekaterinburg",
  language: "ru",
  status: "READY",
  stage: "DONE",
  progress_percent: 100,
  error: null,
  provider: "mock",
  transcript_provider: "mock",
  transcript_model: "mock-demo-v1",
  mock_transcript: true,
  transcript_revision: 1,
  warnings: [],
  audio_available: true,
  audio_retained_until: "2026-12-17T05:00:00Z",
  retention_policy: "keep_for_playback",
  retention_hours: 72,
  can_cancel: false,
  can_retry: false,
  can_retranscribe: true,
  created_at: "2026-12-14T05:00:00Z",
  updated_at: "2026-12-14T05:01:00Z",
  ready_at: "2026-12-14T05:01:00Z",
};

const transcript: TranscriptView = {
  recording_id: "rec-1",
  revision: 1,
  language: "ru",
  duration_ms: 12000,
  provider: "mock",
  model: "mock-demo-v1",
  mock_transcript: true,
  speakers: [{ label: "S1", display_name: null, speaking_seconds: 6 }],
  segments: [
    { segment_id: "seg-1", index: 0, start_ms: 0, end_ms: 3000, speaker: "S1", text: "Решили утвердить бюджет.", edited: false, original_text: null, confidence: 0.9 },
    { segment_id: "seg-2", index: 1, start_ms: 65000, end_ms: 68000, speaker: null, text: "Мария, подготовь отчет.", edited: false, original_text: null, confidence: null },
  ],
  next_cursor: null,
};

function item(overrides: Partial<ItemView>): ItemView {
  return {
    item_id: "item-1",
    kind: "decision",
    text: "Утвердить бюджет",
    assignee: null,
    due_date: null,
    due_text: null,
    origin: "ai",
    review_status: "proposed",
    edited: false,
    needs_review: false,
    sources: [{ segment_id: "seg-1", index: 0, start_ms: 0 }],
    ...overrides,
  };
}

const minutes: MinutesView = {
  recording_id: "rec-1",
  schema_version: 1,
  summary: "Синтетическая сводка",
  summary_origin: "ai",
  open_questions: [],
  generated_by: "mock-rules",
  generated_at: "2026-12-14T05:01:00Z",
  transcript_revision: 1,
  stale: false,
  warnings: [],
  decisions: [item({})],
  action_items: [
    item({
      item_id: "item-2",
      kind: "action_item",
      text: "Подготовить отчет",
      assignee: "Мария",
      due_text: "до пятницы",
      sources: [{ segment_id: "seg-2", index: 1, start_ms: 65000 }],
    }),
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.capabilities.mockResolvedValue(capabilities);
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe("format helpers", () => {
  it("validates files and never invents people or deadlines", () => {
    expect(validateRecordingFile(new File([], "a.wav"), capabilities)).toMatch(/пустой/);
    expect(validateRecordingFile(new File(["x"], "a.exe"), capabilities)).toMatch(/Формат/);
    expect(validateRecordingFile(new File(["x"], "a.m4a"), capabilities)).toBeNull();
    expect(formatTimestamp(65_000)).toBe("01:05");
    expect(formatTimestamp(3_725_000)).toBe("1:02:05");
    expect(speakerName(null, [])).toBe("Участник не определен");
    expect(assigneeLabel({ assignee: null })).toBe("не назван");
    expect(dueLabel({ due_date: null, due_text: "до пятницы" })).toBe("«до пятницы», дата не определена");
    expect(dueLabel({ due_date: "2026-12-18", due_text: null })).toBe("18.12.2026");
    expect(errorLabel("worker_crashed")).toMatch(/прерывалась/);
  });

  it("keeps the browser's own offset for the meeting time", () => {
    const iso = localInputToIso("2026-12-14T10:00");
    expect(iso).toMatch(/^2026-12-14T10:00:00[+-]\d\d:\d\d$/);
    expect(localInputToIso("")).toBeNull();
  });
});

describe("RecordingUploadForm", () => {
  it("explains local speech without promising AI minutes", () => {
    render(<RecordingUploadForm capabilities={{
      ...capabilities, provider: "faster_whisper", mock_transcription: false, minutes_extractor: "none",
    }} onSubmit={vi.fn()} />);
    expect(screen.getByText(/Аудио обрабатывается локально/)).toBeInTheDocument();
    expect(screen.getByText(/выделение поручений отключены/)).toBeInTheDocument();
    expect(screen.queryByText(/GigaChat|синтетическая/)).not.toBeInTheDocument();
  });

  it("shows processor and retention before consent and submits the chosen policy", async () => {
    const user = userEvent.setup({ applyAccept: false });
    const onSubmit = vi.fn();
    render(<RecordingUploadForm capabilities={capabilities} onSubmit={onSubmit} />);
    expect(screen.getByRole("note")).toHaveTextContent(/mock/);
    expect(screen.getByText(/не передается третьим лицам/)).toBeInTheDocument();
    const submit = screen.getByRole("button", { name: "Загрузить и расшифровать" });
    await user.upload(screen.getByLabelText("Запись встречи"), new File(["RIFF"], "planerka.wav", { type: "audio/wav" }));
    expect(screen.getByLabelText("Название")).toHaveValue("planerka");
    expect(submit).toBeDisabled();
    await user.click(screen.getByLabelText("Хранить 72 часа для прослушивания"));
    expect(screen.getByText(/хранится 72 ч после обработки/)).toBeInTheDocument();
    await user.click(screen.getByLabelText(/согласны на ее расшифровку/));
    await user.click(submit);
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "planerka",
        retentionPolicy: "keep_for_playback",
        retentionHours: null,
        consentTextVersion: "2026-12-14",
        meetingAt: null,
      }),
    );
  });

  it("validates a custom retention period", async () => {
    const user = userEvent.setup({ applyAccept: false });
    render(<RecordingUploadForm capabilities={capabilities} onSubmit={vi.fn()} />);
    await user.upload(screen.getByLabelText("Запись встречи"), new File(["RIFF"], "a.wav"));
    await user.click(screen.getByLabelText("Свой срок хранения"));
    await user.click(screen.getByLabelText(/согласны на ее расшифровку/));
    const hours = screen.getByLabelText(/Часов/);
    await user.clear(hours);
    await user.type(hours, "9999");
    expect(screen.getByRole("button", { name: "Загрузить и расшифровать" })).toBeDisabled();
  });

  it("shows a disabled state", () => {
    render(<RecordingUploadForm capabilities={{ ...capabilities, enabled: false }} onSubmit={vi.fn()} />);
    expect(screen.getByText(/не включен/)).toBeInTheDocument();
  });
});

describe("MeetingsPage", () => {
  it("lists recordings with status and the mock marker", async () => {
    api.capabilities.mockResolvedValue(capabilities);
    api.list.mockResolvedValue({ items: [recording, { ...recording, recording_id: "rec-2", title: "Вторая", status: "FAILED", mock_transcript: false }], next_cursor: null });
    render(
      <MemoryRouter>
        <MeetingsPage />
      </MemoryRouter>,
    );
    const list = await screen.findByRole("list");
    expect(within(list).getByRole("link", { name: "Синтетическая планерка" })).toHaveAttribute("href", "/meetings/rec-1");
    expect(within(list).getByText("Готово")).toBeInTheDocument();
    expect(within(list).getByText("Ошибка")).toBeInTheDocument();
    expect(screen.getByText(/1.5 из 2048 МБ/)).toBeInTheDocument();
  });
});

function renderDetail(path = "/meetings/rec-1") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/meetings/:recordingId" element={<MeetingDetailPage />} />
        <Route path="/meetings" element={<p>Список встреч</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("MeetingDetailPage", () => {
  beforeEach(() => {
    api.get.mockResolvedValue(recording);
    api.transcript.mockResolvedValue(transcript);
    api.minutes.mockResolvedValue(minutes);
  });

  it.each([
    ["transcript_segment", "seg-2", "segment-seg-2"],
    ["meeting_action_item", "item-2", "item-item-2"],
    ["meeting_decision", "item-1", "item-item-1"],
  ] as const)("focuses %s citations after loading without autoplay", async (source_type, segment_id, id) => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    renderDetail(sourcePath({ source_id: "rec-1", source_type, segment_id }));
    await waitFor(() => expect(document.getElementById(id)).toHaveFocus());
    if (source_type === "transcript_segment") expect(document.activeElement).toHaveAttribute("aria-current", "true");
    expect(play).not.toHaveBeenCalled();
    play.mockRestore();
  });

  it("labels mock STT and AI proposals and confirms an item", async () => {
    const user = userEvent.setup();
    api.reviewItem.mockResolvedValue({ ...minutes, decisions: [item({ review_status: "confirmed" })] });
    renderDetail();
    expect(await screen.findByText(/синтетическая \(mock STT\)/)).toBeInTheDocument();
    expect(screen.getByText("MOCK STT")).toBeInTheDocument();
    const decision = screen.getByText("Утвердить бюджет").closest("li") as HTMLElement;
    expect(within(decision).getByText("ИИ")).toBeInTheDocument();
    expect(within(decision).getByText("предложено")).toBeInTheDocument();
    await user.click(within(decision).getByRole("button", { name: "Подтвердить" }));
    expect(api.reviewItem).toHaveBeenCalledWith("rec-1", "item-1", "confirm");
    const updated = (await screen.findByText("подтверждено")).closest("li") as HTMLElement;
    expect(within(updated).getByText("Утвердить бюджет")).toBeInTheDocument();
    const action = screen.getByText("Подготовить отчет").closest("li") as HTMLElement;
    expect(within(action).getByText(/«до пятницы», дата не определена/)).toBeInTheDocument();
  });

  it("jumps to the cited timecode in the player and the transcript", async () => {
    const user = userEvent.setup();
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    renderDetail();
    const action = (await screen.findByText("Подготовить отчет")).closest("li") as HTMLElement;
    await user.click(within(action).getByRole("button", { name: "01:05" }));
    const audio = document.querySelector("audio") as HTMLAudioElement;
    expect(audio.getAttribute("src")).toBe("/api/v1/meetings/recordings/rec-1/audio");
    expect(audio.currentTime).toBe(65);
    expect(play).toHaveBeenCalled();
    expect(document.getElementById("segment-seg-2")).toHaveAttribute("aria-current", "true");
  });

  it("edits a transcript segment in place and keeps its id", async () => {
    const user = userEvent.setup();
    api.editSegment.mockResolvedValue({ ...transcript.segments[0], text: "Решили утвердить бюджет на квартал.", edited: true, original_text: "Решили утвердить бюджет." });
    renderDetail();
    const segment = await screen.findByText("Решили утвердить бюджет.");
    await user.click(within(segment.closest("li") as HTMLElement).getByRole("button", { name: "Исправить фрагмент" }));
    const editor = screen.getByLabelText("Текст фрагмента");
    await user.clear(editor);
    await user.type(editor, "Решили утвердить бюджет на квартал.");
    await user.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(api.editSegment).toHaveBeenCalledWith("rec-1", "seg-1", "Решили утвердить бюджет на квартал.");
    expect(await screen.findByText("Решили утвердить бюджет на квартал.")).toBeInTheDocument();
    expect(screen.getByText("изменено")).toBeInTheDocument();
  });

  it("shows progress while processing and a readable failure", async () => {
    api.get.mockResolvedValueOnce({ ...recording, status: "PROCESSING", stage: "TRANSCRIBING", progress_percent: 40, can_cancel: true, audio_available: true });
    const first = renderDetail();
    expect(await screen.findByText("Распознавание речи · 40%")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отменить обработку" })).toBeInTheDocument();
    expect(document.querySelector("audio")).toBeNull();
    first.unmount();
    api.get.mockResolvedValueOnce({ ...recording, status: "FAILED", error: "too_long", can_retry: true, can_retranscribe: false });
    renderDetail();
    expect(await screen.findByRole("alert")).toHaveTextContent("запись длиннее допустимого");
    expect(screen.getByRole("button", { name: "Повторить обработку" })).toBeInTheDocument();
  });

  it("deletes the meeting only after confirmation", async () => {
    const user = userEvent.setup();
    const confirm = vi.spyOn(window, "confirm");
    api.remove.mockResolvedValue(undefined);
    renderDetail();
    const button = await screen.findByRole("button", { name: "Удалить встречу" });
    confirm.mockReturnValueOnce(false);
    await user.click(button);
    expect(api.remove).not.toHaveBeenCalled();
    confirm.mockReturnValueOnce(true);
    await user.click(button);
    await waitFor(() => expect(screen.getByText("Список встреч")).toBeInTheDocument());
    expect(api.remove).toHaveBeenCalledWith("rec-1");
  });
});
