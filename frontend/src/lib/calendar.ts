import type { CalendarEvent, CalendarView } from "../types";

export interface CalendarRange {
  start: Date;
  end: Date;
}

export function calendarRange(anchor: Date, view: CalendarView): CalendarRange {
  const start = new Date(anchor);
  start.setHours(0, 0, 0, 0);
  if (view === "week") {
    start.setDate(start.getDate() - ((start.getDay() + 6) % 7));
  }
  const end = new Date(start);
  end.setDate(end.getDate() + (view === "week" ? 7 : 1));
  return { start, end };
}

export function shiftCalendarAnchor(anchor: Date, view: CalendarView, direction: number): Date {
  const shifted = new Date(anchor);
  shifted.setDate(shifted.getDate() + direction * (view === "week" ? 7 : 1));
  return shifted;
}

export function filterCalendarEvents(
  events: CalendarEvent[],
  query: string,
  calendarId: string,
): CalendarEvent[] {
  const normalized = query.trim().toLocaleLowerCase("ru-RU");
  return events.filter((event) => {
    if (calendarId !== "all" && event.calendar_id !== calendarId) return false;
    if (!normalized) return true;
    return [event.summary, event.description, event.location, event.ai_summary, event.next_step]
      .filter(Boolean)
      .some((value) => value?.toLocaleLowerCase("ru-RU").includes(normalized));
  });
}

// The API groups daily_load by the original event zone, falling back to UTC.
function inZone(locale: string, timeZone: string, options: Intl.DateTimeFormatOptions) {
  try {
    return new Intl.DateTimeFormat(locale, { ...options, timeZone });
  } catch {
    return new Intl.DateTimeFormat(locale, { ...options, timeZone: "UTC" });
  }
}

export function formatEventTime(event: CalendarEvent, end = false): string {
  if (event.all_day) return "Весь день";
  return inZone("ru-RU", event.time_zone, { hour: "2-digit", minute: "2-digit" })
    .format(new Date(end ? event.end_at : event.start_at));
}

export function eventDateKey(event: CalendarEvent): string {
  return inZone("sv-SE", event.time_zone, { year: "numeric", month: "2-digit", day: "2-digit" })
    .format(new Date(event.start_at));
}

export function dateKey(day: Date): string {
  return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
}

// Source time zones are unknown until the response arrives. Cover UTC+14 to UTC-12,
// then select only events whose local start date belongs to the displayed period.
export function calendarQuery(range: CalendarRange) {
  const start = dateKey(range.start);
  const end = dateKey(range.end);
  return {
    start: new Date(`${start}T00:00:00+14:00`).toISOString(),
    end: new Date(`${end}T00:00:00-12:00`).toISOString(),
    contains: (key: string) => key >= start && key < end,
  };
}

export function formatCalendarDay(value: Date): string {
  return new Intl.DateTimeFormat("ru-RU", {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(value);
}

export function formatEventDateTime(value: string, timeZone: string): string {
  return inZone("ru-RU", timeZone, { dateStyle: "medium", timeStyle: "short" })
    .format(new Date(value));
}
