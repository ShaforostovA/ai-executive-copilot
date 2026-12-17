import { describe, expect, it } from "vitest";
import { calendarRange, calendarQuery, eventDateKey, filterCalendarEvents, formatEventTime, shiftCalendarAnchor } from "./calendar";
import type { CalendarEvent } from "../types";

const event: CalendarEvent = {
  event_id: "event-1",
  calendar_id: "work",
  uid: "uid-1",
  occurrence_id: "uid-1:master",
  summary: "Стратегическая сессия",
  description: "Подготовить решение",
  location: "Переговорная",
  start_at: "2026-12-15T07:00:00Z",
  end_at: "2026-12-15T08:00:00Z",
  time_zone: "Europe/Moscow",
  all_day: false,
  status: "CONFIRMED",
  conflict_event_ids: [],
  source_id: null,
};

describe("calendar helpers", () => {
  it("uses Monday-based week and day ranges", () => {
    const range = calendarRange(new Date("2026-12-17T15:00:00"), "week");
    expect(range.start.getDay()).toBe(1);
    expect(range.end.getTime() - range.start.getTime()).toBe(7 * 24 * 60 * 60 * 1000);
    const shifted = shiftCalendarAnchor(new Date("2026-12-17"), "day", -1);
    expect(shifted.getDate()).toBe(16);
  });

  it("groups a UTC event by its source timezone across local midnight", () => {
    const utcEvent = { ...event, start_at: "2026-12-17T22:30:00Z", end_at: "2026-12-17T23:30:00Z", time_zone: "Europe/Moscow" };
    expect(eventDateKey(utcEvent)).toBe("2026-12-18");
    expect(formatEventTime(utcEvent)).toBe("01:30");
    const period = calendarQuery(calendarRange(new Date("2026-12-17T12:00:00"), "day"));
    expect(period.start).toBe("2026-12-16T10:00:00.000Z");
    expect(period.contains(eventDateKey(utcEvent))).toBe(false);
  });

  it("filters by text and calendar and preserves source timezone", () => {
    expect(filterCalendarEvents([event], "решение", "work")).toHaveLength(1);
    expect(filterCalendarEvents([event], "отсутствует", "work")).toHaveLength(0);
    expect(filterCalendarEvents([event], "", "personal")).toHaveLength(0);
    expect(formatEventTime(event)).toBe("10:00");
  });
});
