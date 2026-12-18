import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { CalendarEvent } from "../types";
import { CalendarPage } from "./CalendarPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, api: { ...actual.api, integrations: vi.fn().mockResolvedValue([]), calendarEvents: vi.fn() } };
});

const mocked = vi.mocked(api.calendarEvents);
const now = new Date();
const end = new Date(now.getTime() + 60 * 60 * 1000);
const baseEvent: CalendarEvent = {
  event_id: "event-1",
  calendar_id: "work",
  uid: "uid-1",
  occurrence_id: "uid-1:master",
  summary: "Важная стратегическая встреча",
  description: "Подготовить квартальное решение",
  location: "Переговорная",
  start_at: now.toISOString(),
  end_at: end.toISOString(),
  time_zone: "Europe/Moscow",
  all_day: false,
  status: "CONFIRMED",
  conflict_event_ids: ["event-2"],
  source_id: "source-1",
  score: 88,
  ai_summary: "Краткое AI-резюме",
  importance_reason: "Дедлайн",
  next_step: "Подготовить документ",
};
const second = {
  ...baseEvent,
  event_id: "event-2",
  occurrence_id: "uid-2:master",
  summary: "Пересекающееся ревью",
  conflict_event_ids: ["event-1"],
};

afterEach(() => vi.clearAllMocks());

describe("CalendarPage", () => {
  it("renders conflicts, importance, upcoming and meeting details", async () => {
    mocked.mockResolvedValue({
      events: [baseEvent, second],
      daily_load: [{ date: now.toISOString().slice(0, 10), event_count: 2, total_minutes: 120 }],
    });
    render(<CalendarPage />, { wrapper: withAuth(createAuthValue(), ["/calendar"]) });

    expect(await screen.findByRole("heading", { name: "Важная стратегическая встреча" })).toBeInTheDocument();
    expect(screen.getAllByText(/Конфликт расписания/)).toHaveLength(2);
    expect(screen.getAllByText("Важное")).toHaveLength(2);
    expect(screen.getByText("Ближайшие встречи")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getAllByRole("button", { name: "Подробнее" })[0]);
    expect(screen.getByText("Подготовить документ")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть источник" })).toHaveAttribute("href", "/sources/source-1");
    await user.click(screen.getByRole("button", { name: "Неделя" }));
    expect(screen.getByRole("button", { name: "Неделя" })).toHaveAttribute("aria-pressed", "true");
  });

  it("does not repeat the title in the analysis or expanded description", async () => {
    const repeated = " " + baseEvent.summary + " ";
    mocked.mockResolvedValue({ events: [{ ...baseEvent, ai_summary: repeated, description: repeated }], daily_load: [] });
    const { container } = render(<CalendarPage />, { wrapper: withAuth(createAuthValue(), ["/calendar"]) });
    await userEvent.setup().click(await screen.findByRole("button", { name: "Подробнее" }));
    expect(container.querySelector("article.calendar-event")?.textContent?.split(baseEvent.summary)).toHaveLength(2);
  });

  it("shows empty integration guidance", async () => {
    mocked.mockResolvedValue({ events: [], daily_load: [] });
    render(<CalendarPage />, { wrapper: withAuth(createAuthValue(), ["/calendar"]) });
    expect(await screen.findByText("В выбранном периоде нет событий")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Подключить календарь" })).toBeInTheDocument();
  });
});
