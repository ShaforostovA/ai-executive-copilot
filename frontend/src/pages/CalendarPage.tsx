import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { ApiError, api } from "../lib/api";
import {
  calendarRange,
  eventDateKey,
  filterCalendarEvents,
  formatCalendarDay,
  formatEventDateTime,
  formatEventTime,
  shiftCalendarAnchor,
} from "../lib/calendar";
import type { CalendarEvent, CalendarEventsResponse, CalendarView } from "../types";

export function CalendarPage() {
  const auth = useAuth();
  const [view, setView] = useState<CalendarView>("day");
  const [anchor, setAnchor] = useState(() => new Date());
  const [data, setData] = useState<CalendarEventsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [calendarId, setCalendarId] = useState("all");
  const [expanded, setExpanded] = useState<string | null>(null);
  const range = useMemo(() => calendarRange(anchor, view), [anchor, view]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await api.calendarEvents(range.start.toISOString(), range.end.toISOString()));
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 401) {
        auth.expireSession();
        return;
      }
      setError(reason instanceof Error ? reason.message : "Неизвестная ошибка.");
    } finally {
      setLoading(false);
    }
  }, [auth, range]);

  useEffect(() => {
    let active = true;
    api.calendarEvents(range.start.toISOString(), range.end.toISOString())
      .then((result) => {
        if (active) setData(result);
      })
      .catch((reason: unknown) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 401) {
          auth.expireSession();
          return;
        }
        setError(reason instanceof Error ? reason.message : "Неизвестная ошибка.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [auth, range]);

  const filtered = useMemo(
    () => filterCalendarEvents(data?.events ?? [], query, calendarId),
    [data, query, calendarId],
  );
  const calendars = useMemo(
    () => Array.from(new Map(
      (data?.events ?? []).map((event) => [event.calendar_id, event.calendar_id]),
    ).keys()).sort(),
    [data],
  );
  const [loadedAt] = useState(() => Date.now());
  const upcoming = useMemo(
    () => filtered
      .filter((event) => new Date(event.end_at).getTime() >= loadedAt)
      .sort((left, right) => left.start_at.localeCompare(right.start_at))
      .slice(0, 5),
    [filtered, loadedAt],
  );
  const days = useMemo(() => Array.from({ length: view === "week" ? 7 : 1 }, (_, index) => {
    const day = new Date(range.start);
    day.setDate(day.getDate() + index);
    return day;
  }), [range, view]);

  return (
    <div className="calendar-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Расписание руководителя</p>
          <h1>Календарь</h1>
        </div>
        <Link className="button button-secondary" to="/integrations">Настроить интеграцию</Link>
      </div>
      {data?.schedule_summary ? <p className="notice" role="status">{data.schedule_summary}</p> : null}

      <section className="calendar-toolbar" aria-label="Параметры календаря">
        <div className="segmented-control" aria-label="Представление">
          <button type="button" aria-pressed={view === "day"} onClick={() => setView("day")}>День</button>
          <button type="button" aria-pressed={view === "week"} onClick={() => setView("week")}>Неделя</button>
        </div>
        <div className="calendar-navigation">
          <button className="button button-secondary" type="button" onClick={() => setAnchor(shiftCalendarAnchor(anchor, view, -1))}>
            Назад
          </button>
          <button className="button button-secondary" type="button" onClick={() => setAnchor(new Date())}>
            Сегодня
          </button>
          <button className="button button-secondary" type="button" onClick={() => setAnchor(shiftCalendarAnchor(anchor, view, 1))}>
            Вперед
          </button>
        </div>
        <label>
          Поиск по событиям
          <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        <label>
          Календарь
          <select value={calendarId} onChange={(event) => setCalendarId(event.target.value)}>
            <option value="all">Все календари</option>
            {calendars.map((id) => <option value={id} key={id}>{id}</option>)}
          </select>
        </label>
      </section>

      {loading ? <LoadingState label="Загружаем календарь…" /> : null}
      {!loading && error ? <ErrorState message={error} onRetry={() => void load()} /> : null}
      {!loading && !error && data?.events.length === 0 ? (
        <div className="state-panel">
          <h2>В выбранном периоде нет событий</h2>
          <p>Подключите календарь, выберите его и выполните синхронизацию на странице интеграций.</p>
          <Link to="/integrations">Перейти к интеграциям</Link>
        </div>
      ) : null}
      {!loading && !error && data && data.events.length > 0 && filtered.length === 0 ? (
        <EmptyState />
      ) : null}

      {!loading && !error && data && upcoming.length > 0 ? (
        <section className="upcoming-panel" aria-labelledby="upcoming-heading">
          <h2 id="upcoming-heading">Ближайшие встречи</h2>
          <ul>
            {upcoming.map((event) => (
              <li key={event.event_id}>
                <a href={`#event-${event.event_id}`}>{event.summary}</a>
                <time>{formatEventDateTime(event.start_at, event.time_zone)}</time>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {!loading && !error && filtered.length > 0 ? (
        <div className={`calendar-${view}-grid`}>
          {days.map((day) => {
            const key = `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
            const events = filtered.filter((event) => eventDateKey(event) === key);
            const loadInfo = data?.daily_load.find((item) => item.date === key);
            return (
              <section className="calendar-day" key={key} aria-labelledby={`day-${key}`}>
                <div className="calendar-day-heading">
                  <h2 id={`day-${key}`}>{formatCalendarDay(day)}</h2>
                  {loadInfo ? (
                    <span className={loadInfo.total_minutes > 240 ? "load-warning" : "muted"}>
                      {loadInfo.event_count} событий · {loadInfo.total_minutes} мин.
                      {loadInfo.total_minutes > 240 ? " · Высокая нагрузка" : ""}
                    </span>
                  ) : <span className="muted">Свободно</span>}
                </div>
                {events.length === 0 ? <p className="muted">Нет событий</p> : null}
                <div className="calendar-events">
                  {events.map((event) => (
                    <CalendarEventCard
                      event={event}
                      expanded={expanded === event.event_id}
                      onToggle={() => setExpanded(expanded === event.event_id ? null : event.event_id)}
                      deadline={data?.deadline_event_ids?.includes(event.event_id) ?? false}
                      key={event.event_id}
                    />
                  ))}
                </div>
              </section>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function CalendarEventCard({
  event,
  expanded,
  onToggle,
  deadline,
}: {
  event: CalendarEvent;
  expanded: boolean;
  onToggle: () => void;
  deadline: boolean;
}) {
  return (
    <article className="calendar-event" id={`event-${event.event_id}`} data-testid="calendar-event">
      <div className="calendar-event-time">
        <time>{formatEventTime(event)}</time>
        {event.all_day ? null : <span>{formatEventDateTime(event.end_at, event.time_zone).split(", ").pop()}</span>}
      </div>
      <div className="calendar-event-body">
        <div className="card-badges">
          {(event.score ?? 0) >= 70 ? <span className="priority-badge priority-high">Важное</span> : null}
          {deadline ? <span className="priority-badge priority-high">Дедлайн близко</span> : null}
          {event.conflict_event_ids.length > 0 ? (
            <span className="priority-badge priority-critical">
              Конфликт расписания · {event.conflict_event_ids.length}
            </span>
          ) : null}
        </div>
        <h3>{event.summary}</h3>
        {event.location ? <p className="muted">{event.location}</p> : null}
        {event.ai_summary ? <p>{event.ai_summary}</p> : null}
        <button className="button button-secondary button-small" type="button" onClick={onToggle} aria-expanded={expanded}>
          {expanded ? "Скрыть подробности" : "Подробнее"}
        </button>
        {expanded ? (
          <div className="calendar-event-details">
            <dl>
              <div><dt>Начало</dt><dd>{formatEventDateTime(event.start_at, event.time_zone)}</dd></div>
              <div><dt>Окончание</dt><dd>{formatEventDateTime(event.end_at, event.time_zone)}</dd></div>
              <div><dt>Часовой пояс</dt><dd>{event.time_zone}</dd></div>
            </dl>
            {event.description ? <p>{event.description}</p> : null}
            {event.importance_reason ? (
              <div className="action-item"><span>Причина важности</span><strong>{event.importance_reason}</strong></div>
            ) : null}
            {event.next_step ? (
              <div className="action-item"><span>Рекомендация</span><strong>{event.next_step}</strong></div>
            ) : null}
            {event.source_id ? <Link to={`/sources/${event.source_id}`}>Открыть источник</Link> : null}
          </div>
        ) : null}
      </div>
    </article>
  );
}
