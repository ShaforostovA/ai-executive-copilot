import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { assigneeLabel, dueLabel, formatTimestamp, speakerName, validateRecordingFile } from "./format";
import { MeetingMinutesView } from "./MeetingMinutesView";
import { MeetingsPrototype } from "./MeetingsPrototype";
import { demoCapabilities, demoMinutes, demoRecording, demoTranscript } from "./mockData";
import { RecordingUploadForm } from "./RecordingUploadForm";

function audioFile(name: string, size = 1024) {
  return new File([new Uint8Array(size)], name, { type: "application/octet-stream" });
}

describe("format helpers", () => {
  it("validates files on the client before upload", () => {
    expect(validateRecordingFile(audioFile("meeting.m4a"), demoCapabilities)).toBeNull();
    expect(validateRecordingFile(audioFile("meeting.mov"), demoCapabilities)).toMatch(/не поддерживается/);
    expect(validateRecordingFile(audioFile("meeting.wav", 0), demoCapabilities)).toBe("Файл пустой.");
    const big = { ...demoCapabilities, max_upload_mb: 1 };
    expect(validateRecordingFile(audioFile("meeting.wav", 2 * 1024 * 1024), big)).toMatch(/больше 1 МБ/);
  });

  it("formats timestamps and never invents people or deadlines", () => {
    expect(formatTimestamp(65_400)).toBe("01:05");
    expect(formatTimestamp(3_725_000)).toBe("1:02:05");
    expect(speakerName("S2", demoTranscript.speakers)).toBe("Спикер 2");
    expect(speakerName("S1", [{ label: "S1", display_name: "Анна", speaking_seconds: 1 }])).toBe("Анна");
    expect(speakerName(null, [])).toBe("Участник не определен");
    const unnamed = { text: "x", assignee: null, due_date: null, due_text: null, source_segments: [] };
    expect(assigneeLabel(unnamed)).toBe("не назван");
    expect(dueLabel(unnamed)).toBe("не назван");
    expect(dueLabel({ ...unnamed, due_text: "до пятницы" })).toBe("«до пятницы», дата не определена");
    expect(dueLabel({ ...unnamed, due_date: "2026-12-12", due_text: "до 12.12" })).toBe("12.12.2026 («до 12.12»)");
  });
});

describe("RecordingUploadForm", () => {
  it("requires a valid file, a title and the participants' consent", async () => {
    // applyAccept: false — simulate a user who bypasses the picker filter (drag & drop, "All files").
    const user = userEvent.setup({ applyAccept: false });
    const onSubmit = vi.fn();
    render(<RecordingUploadForm capabilities={demoCapabilities} onSubmit={onSubmit} />);
    const submit = screen.getByRole("button", { name: "Загрузить и расшифровать" });
    expect(submit).toBeDisabled();
    expect(screen.getByText(/обрабатывается на наших серверах/)).toBeInTheDocument();
    expect(screen.getByText(/удаляется сразу после расшифровки/)).toBeInTheDocument();

    await user.upload(screen.getByLabelText("Запись встречи"), audioFile("notes.txt"));
    expect(screen.getByRole("alert")).toHaveTextContent("не поддерживается");
    await user.upload(screen.getByLabelText("Запись встречи"), audioFile("meeting.m4a"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Название"), "Совещание");
    expect(submit).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /согласны на ее расшифровку/ }));
    expect(submit).toBeEnabled();
    await user.click(submit);
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({ title: "Совещание", meetingDate: null, consentConfirmed: true }),
    );
  });

  it("names the external processor when audio leaves the infrastructure", () => {
    render(
      <RecordingUploadForm
        capabilities={{ ...demoCapabilities, audio_leaves_infrastructure: true, processor: "Облачный STT", audio_retention_hours: 24 }}
        onSubmit={vi.fn()}
      />,
    );
    expect(screen.getByText(/передано на распознавание: Облачный STT/)).toBeInTheDocument();
    expect(screen.getByText(/хранится 24 ч/)).toBeInTheDocument();
  });

  it("shows a disabled state", () => {
    render(<RecordingUploadForm capabilities={{ ...demoCapabilities, enabled: false }} onSubmit={vi.fn()} />);
    expect(screen.getByText("Стенографист не включен на этом сервере.")).toBeInTheDocument();
  });
});

describe("MeetingMinutesView", () => {
  it("renders decisions, action items without invented assignees and the transcript", async () => {
    const user = userEvent.setup();
    render(<MeetingMinutesView recording={demoRecording} transcript={demoTranscript} minutes={demoMinutes} />);
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Мария");
    expect(rows[1]).toHaveTextContent("12.12.2026");
    expect(rows[2]).toHaveTextContent("не назван");
    expect(screen.getAllByText("Спикер 1:", { exact: false }).length).toBe(4);
    expect(screen.getAllByText("00:24").length).toBeGreaterThan(0);
    await user.click(within(rows[1]).getByRole("button", { name: "фрагмент 5" }));
    expect(document.getElementById("segment-4")).toHaveAttribute("aria-current", "true");
  });

  it("shows progress and failures instead of minutes", () => {
    const { rerender } = render(
      <MeetingMinutesView
        recording={{ ...demoRecording, status: "PROCESSING", stage: "TRANSCRIBING", progress_percent: 40 }}
        transcript={null}
        minutes={null}
      />,
    );
    expect(screen.getByText("Распознавание речи · 40%")).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "Ход обработки" })).toHaveAttribute("value", "40");
    rerender(
      <MeetingMinutesView recording={{ ...demoRecording, status: "FAILED", error: "too_long" }} transcript={null} minutes={null} />,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("too_long");
  });

  it("prototype page works end to end on DEMO data without network", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    render(<MeetingsPrototype />);
    await user.upload(screen.getByLabelText("Запись встречи"), audioFile("demo.wav"));
    await user.type(screen.getByLabelText("Название"), "Тест");
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Загрузить и расшифровать" }));
    expect(screen.getByRole("status")).toHaveTextContent("не отправлен");
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });
});
