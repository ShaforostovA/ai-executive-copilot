import { useRef, useEffect, useMemo, useState } from "react";
import { Planner } from "../components/Planner";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { ErrorState, LoadingState } from "../components/States";
import {TimeZonePicker} from "../components/TimeZonePicker";
import {localStamp,deviceZone,cityName,type Preferences} from "../lib/zones";
import { request,ApiError, api } from "../lib/api";
import {
  calendarRange,
  calendarQuery,
  dateKey,
  eventDateKey,
  filterCalendarEvents,
  formatCalendarDay,
  formatEventDateTime,
  formatEventTime,
  shiftCalendarAnchor,
} from "../lib/calendar";
import type { CalendarEvent, CalendarEventsResponse, CalendarView } from "../types";

function minutes(events: CalendarEvent[]) {
  return events.reduce((sum, event) =>
    sum + Math.max(0, Math.floor((Date.parse(event.end_at) - Date.parse(event.start_at)) / 60000)), 0);
}

function conflictCount(events: CalendarEvent[]) {
  const ids = new Set(events.map((event) => event.event_id));
  return events.reduce((sum, event) =>
    sum + event.conflict_event_ids.filter((id) => ids.has(id) && id > event.event_id).length, 0);
}

function periodLabel(days: Date[]) {
  const first = days[0];
  const last = days[days.length - 1];
  const full = (day: Date) => day.toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" });
  if (days.length === 1) {
    const label = first.toLocaleDateString("ru-RU", { weekday: "long" });
    return label[0].toUpperCase() + label.slice(1) + ", " + full(first);
  }
  return first.getMonth() === last.getMonth()
    ? `${first.getDate()}–${full(last)}`
    : `${full(first)} — ${full(last)}`;
}

export function CalendarPage() {
  const auth = useAuth();
  const [view, setView] = useState<CalendarView>("day");
  const [zone,setZone]=useState(deviceZone);
  const [anchor,setAnchor]=useState(()=>new Date(localStamp(new Date(),zone)));
  const touched=useRef(false);
  function changeZone(next:string){touched.current=true;setZone(next);setAnchor(new Date(localStamp(new Date(),next)));}
  useEffect(()=>{
    let active=true;
    request<{preferences:Preferences}>("/api/v1/settings").then(({preferences})=>{
      if(active&&!touched.current&&preferences.timezone){setZone(preferences.timezone);setAnchor(new Date(localStamp(new Date(),preferences.timezone)));}
    }).catch(()=>undefined);
    return ()=>{active=false;};
  },[]);
  const [retry, setRetry] = useState(0);
  const grid = useRef<HTMLDivElement>(null);
  const [result, setResult] = useState<{
    key: string; data?: CalendarEventsResponse; error?: string; setup?: string;
  }>();
  const [query, setQuery] = useState("");
  const [calendarId, setCalendarId] = useState("all");
  const [expanded, setExpanded] = useState<string | null>(null);
  const range = useMemo(() => calendarRange(anchor, view), [anchor, view]);

  const period = useMemo(() => calendarQuery(range), [range]);
  const key = period.start + period.end + ":" + retry+zone;
  const current = result?.key === key ? result : undefined;
  const loading = !current;
  const data = current?.data;
  const error = current?.error;

  const selected = dateKey(anchor);

  useEffect(() => {
    let active = true;
    api.calendarEvents(period.start, period.end).then(async (response) => {
      if (!active) return;
      const events = response.events.map((event) => event.all_day ? event : { ...event, time_zone: zone })
        .filter((event) => period.contains(eventDateKey(event)));
      const data = { ...response, events };
      setResult({ key, data });
      if (events.length) return;
      try {
        const integration = (await api.integrations()).find((item) => item.provider === "yandex_calendar");
        let setup: string | undefined;
        if (!integration?.credentials_configured) setup = "Подключить календарь";
        else if (!(await api.calendars()).calendars.some((item) => item.selected)) setup = "Выбрать календарь";
        else if (!integration.last_sync_at) setup = "Выполнить первую синхронизацию";
        if (active) setResult({ key, data, setup });
      } catch {
        if (active) setResult({ key, data, setup: "Проверить состояние интеграции" });
      }
    }).catch((reason: unknown) => {
      if (!active) return;
      if (reason instanceof ApiError && reason.status === 401) auth.expireSession();
      else setResult({ key, error: reason instanceof Error ? reason.message : "Ошибка календаря." });
    });
    return () => { active = false; };
  }, [auth, key, period, zone]);

  useEffect(() => {
    const node = grid.current;
    const day = node?.querySelector<HTMLElement>(".selected");
    if (node && day && view === "week" && window.matchMedia?.("(max-width: 699px)")?.matches) {
      node.scrollLeft = day.offsetLeft - node.offsetLeft;
    }
  }, [selected, view, data]);

  const filtered = useMemo(() => filterCalendarEvents(data?.events ?? [], query, calendarId),
    [data, query, calendarId]);
  const calendars = Array.from(new Set((data?.events ?? []).map((event) => event.calendar_id)));
  if (calendarId !== "all" && !calendars.includes(calendarId)) calendars.push(calendarId);
  const byDay = useMemo(() => {
    const groups = new Map<string, CalendarEvent[]>();
    for (const event of filtered) {
      const key = eventDateKey(event);
      const group = groups.get(key) ?? [];
      group.push(event);
      groups.set(key, group);
    }
    return groups;
  }, [filtered]);
  const [loadedAt] = useState(() => Date.now());
  const upcoming = useMemo(
    () => filtered
      .filter((event) => new Date(event.end_at).getTime() >= loadedAt)
      .sort((left, right) => Date.parse(left.start_at) - Date.parse(right.start_at))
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
      <div className="calendar-period">
        <h2>{periodLabel(days)}</h2><details><summary>{cityName(zone)} · изменить пояс</summary><TimeZonePicker label="Часовой пояс календаря" value={zone} onChange={changeZone}/></details>
      </div>
      <section className="calendar-toolbar" aria-label="Параметры календаря">
        <div className="segmented-control" aria-label="Представление">
          <button type="button" aria-pressed={view === "day"} onClick={() => setView("day")}>День</button>
          <button type="button" aria-pressed={view === "week"} onClick={() => setView("week")}>Неделя</button>
        </div>
        <div className="calendar-navigation">
          <button className="button button-secondary" type="button" onClick={() => setAnchor(shiftCalendarAnchor(anchor, view, -1))}>
            Назад
          </button>
          <button className="button button-secondary" type="button" onClick={() => setAnchor(new Date(localStamp(new Date(),zone)))}>
            Сегодня
          </button>
          <button className="button button-secondary" type="button" onClick={() => setAnchor(shiftCalendarAnchor(anchor, view, 1))}>
            Вперёд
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

      {view === "week" && (
        <div className="calendar-scroll">
          <button type="button" className="button button-secondary" onClick={() => grid.current?.scrollBy({ left: -262 })}>← Колонки</button>
          <button type="button" className="button button-secondary" onClick={() => grid.current?.scrollBy({ left: 262 })}>Колонки →</button>
        </div>
      )}
      {loading ? <LoadingState label="Загружаем календарь…" /> : null}
      {error ? <ErrorState message={error} onRetry={() => setRetry((value) => value + 1)} /> : null}
      <Planner zone={zone}/>
      {data && !error && !loading ? (
        <p className="notice" role="status">
          Событий: {filtered.length} · Занято: {minutes(filtered)} мин. · Конфликтов: {conflictCount(filtered)} · Ближайших дедлайнов: {filtered.filter((event) => data.deadline_event_ids?.includes(event.event_id)).length}
        </p>
      ) : null}

      {data && !data.events.length && (
        <div>
          <strong>В выбранном периоде нет событий</strong>
          {current?.setup && <p><Link to="/integrations">{current.setup}</Link></p>}
        </div>
      )}
      {data && data.events.length > 0 && !filtered.length && (
        <p>Нет совпадений. <button className="button button-secondary" onClick={() => { setQuery(""); setCalendarId("all"); }}>Сбросить фильтры</button></p>
      )}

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

      {data ? (
        <div
          ref={grid} key={period.start + view}
          className={`calendar-${view}-grid`}
          role="region"
          aria-label={view === "week" ? "События недели" : "События дня"}
          tabIndex={view === "week" ? 0 : undefined}
        >
          {days.map((day) => {
            const key = dateKey(day);
            const events = byDay.get(key) ?? [];
            const totalMinutes = minutes(events);
            return (
              <section className={key === selected ? "calendar-day selected" : "calendar-day"} key={key} aria-labelledby={`day-${key}`}>
                <div className="calendar-day-heading">
                  <h2 id={`day-${key}`}>{formatCalendarDay(day)}{key === localStamp(new Date(),zone).slice(0,10) && " · Сегодня"}</h2>
                  {events.length ? (
                    <span className={totalMinutes > 240 ? "load-warning" : "muted"}>
                      {events.length} событий · {totalMinutes} мин.
                      {totalMinutes > 240 ? " · Высокая нагрузка" : ""}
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
        <time>{formatEventTime(event)}{!event.all_day && `–${formatEventTime(event, true)}`}</time>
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
        {event.ai_summary && event.ai_summary.trim() !== event.summary.trim() ? <p>{event.ai_summary}</p> : null}
        <button className="button button-secondary button-small" type="button" onClick={onToggle} aria-expanded={expanded}>
          {expanded ? "Скрыть подробности" : "Подробнее"}
        </button>
        {expanded ? (
          <div className="calendar-event-details">
            <dl>
              <div><dt>Начало</dt><dd>{formatEventDateTime(event.start_at, event.time_zone)}</dd></div>
              <div><dt>Окончание</dt><dd>{formatEventDateTime(event.end_at, event.time_zone)}</dd></div>
              <div><dt>Часовой пояс</dt><dd>{cityName(event.time_zone)}</dd></div>
            </dl>
            {event.description && event.description.trim() !== event.summary.trim() ? <p>{event.description}</p> : null}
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
