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

export function formatEventTime(event: CalendarEvent): string {
  if (event.all_day) return "Весь день";
  try {
    return new Intl.DateTimeFormat("ru-RU", {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: event.time_zone,
    }).format(new Date(event.start_at));
  } catch {
    return new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit" })
      .format(new Date(event.start_at));
  }
}

export function eventDateKey(event: CalendarEvent): string {
  if (event.all_day) return event.start_at.slice(0, 10);
  const value = new Date(event.start_at);
  return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;
}

export function formatCalendarDay(value: Date): string {
  return new Intl.DateTimeFormat("ru-RU", {
    weekday: "long",
    day: "numeric",
    month: "long",
  }).format(value);
}

export function formatEventDateTime(value: string, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short", timeZone })
      .format(new Date(value));
  } catch {
    return new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" })
      .format(new Date(value));
  }
}
