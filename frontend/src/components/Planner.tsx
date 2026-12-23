import { useEffect, useRef, useState } from "react";
import { postJson, request } from "../lib/api";
import { dateKey } from "../lib/calendar";

interface Intent { title: string; first: string; last: string; duration: number }
interface Options {
  options: string[]; calendars: Record<string, string>; write: boolean;
  version?: string; synced: string;
}

const path = "/api/v1/calendar/planner/";
function localTime(value: string) {
  const d = new Date(value);
  return dateKey(d) + "T" + d.toTimeString().slice(0, 5);
}

export function Planner() {
  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [zone, setZone] = useState(browserZone);
  const edited = useRef(false);
  const [profileError, setProfileError] = useState(false);
  const [text, setText] = useState("");
  const [intent, setIntent] = useState<Intent>(() => ({
    title: "", first: dateKey(new Date()), last: dateKey(new Date(Date.now() + 604800000)), duration: 30,
  }));
  const [buffer, setBuffer] = useState(10);
  const [workStart, setWorkStart] = useState(9);
  const [workEnd, setWorkEnd] = useState(18);
  useEffect(() => {
    let current = true;
    request<{preferences:{start?:number;end?:number;timezone?:string}}>("/api/v1/settings")
      .then(({preferences}) => {
        if (!current || edited.current) return;
        if (preferences.start !== undefined && preferences.end !== undefined) {
          setWorkStart(preferences.start);
          setWorkEnd(preferences.end);
        }
        if (preferences.timezone) setZone(preferences.timezone);
      })
      .catch(() => { if (current) setProfileError(true); });
    return () => { current = false; };
  }, []);
  const [options, setOptions] = useState<Options>();
  const [start, setStart] = useState("");
  const [target, setTarget] = useState("");
  const [version, setVersion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState("");
  function reset() { edited.current = true; setVersion(""); setError(""); setCreated(""); }
  async function act(step: "intent" | "options" | "preview" | "confirm") {
    if (busy) return;
    setBusy(true);
    reset();
    try {
      const body = { ...intent, zone, buffer, work_start: workStart, work_end: workEnd };
      if (step === "intent") {
        setOptions(undefined);
        setIntent(await postJson<Intent>(path + step, { text, zone }));
      } else if (step === "options") {
        setOptions(undefined);
        const result = await postJson<Options>(path + step, body);
        setOptions(result);
        setStart(result.options.length ? localTime(result.options[0]) : "");
        setTarget(Object.keys(result.calendars)[0]);
      } else if (step === "preview") {
        const result = await postJson<Options>(path + step, {
          ...body, start: new Date(start).toISOString(), calendar_id: target,
        });
        setOptions(result);
        setVersion(result.version ?? "");
      } else {
        const result = await postJson<{ uid: string }>(path + step, { confirmed: true, version });
        setCreated(result.uid);
        setOptions(undefined);
      }
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Ошибка планирования"); }
    finally { setBusy(false); }
  }
  return <details className="planner">
    <summary>Запланировать встречу</summary>
    <fieldset disabled={busy} aria-busy={busy} onChange={reset}>
      <legend>Понедельник — пятница · {zone}</legend>
      {zone !== browserZone && <p>Рабочие часы заданы в {zone}. Варианты и подтверждение показываются по времени устройства · {browserZone}.</p>}
      {profileError && <p role="status">Рабочие часы из профиля недоступны. Проверьте параметры вручную.</p>}
      <label>Запрос для GigaChat
        <input value={text} placeholder="Обсудить бюджет завтра, 45 минут" onChange={(e) => {
          setText(e.target.value); setOptions(undefined);
        }} />
      </label>
      <button type="button" className="button button-secondary" disabled={!text.trim()} onClick={() => void act("intent")}>
        Разобрать запрос с AI
      </button>
      <div className="planner-fields" onChange={() => setOptions(undefined)}>
        <label>Цель<input maxLength={200} value={intent.title} onChange={(e) => setIntent({ ...intent, title: e.target.value })} /></label>
        <label>С даты<input type="date" value={intent.first} onChange={(e) => setIntent({ ...intent, first: e.target.value })} /></label>
        <label>По дату<input type="date" value={intent.last} onChange={(e) => setIntent({ ...intent, last: e.target.value })} /></label>
        <label>Длительность, мин<input type="number" min={15} max={240} value={intent.duration} onChange={(e) => setIntent({ ...intent, duration: Number(e.target.value) })} /></label>
        <label>Перерыв, мин<input type="number" min={0} max={60} value={buffer} onChange={(e) => setBuffer(Number(e.target.value))} /></label>
        <label>Начало рабочего дня<select value={workStart} onChange={(e) => setWorkStart(Number(e.target.value))}>
          {Array.from({ length: 23 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
        </select></label>
        <label>Конец рабочего дня<select value={workEnd} onChange={(e) => setWorkEnd(Number(e.target.value))}>
          {Array.from({ length: 23 }, (_, i) => <option key={i} value={i + 1}>{String(i + 1).padStart(2, "0")}:00</option>)}
        </select></label>
      </div>
      {workEnd <= workStart && <p role="alert">Конец рабочего дня должен быть позже начала.</p>}
      <button className="button" type="button" disabled={!intent.title.trim() || workEnd <= workStart} onClick={() => void act("options")}>Подобрать время</button>
      {options && <>
        <p>Синхронизация {new Date(options.synced).toLocaleString("ru")}. Занятость участников неизвестна. Приглашения не отправляются.</p>
        {!options.options.length && <p>Нет свободных вариантов</p>}
        <div className="planner-fields">
          {options.options.map((value) => <button key={value} className="button button-secondary" type="button"
            onClick={() => { reset(); setStart(localTime(value)); }}>{new Date(value).toLocaleString("ru")}</button>)}
          <label>Начало<input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label>Куда записать<select value={target} onChange={(e) => setTarget(e.target.value)}>
            {Object.entries(options.calendars).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
          </select></label>
        </div>
        {!options.write ? <p>Запись отключена администратором · CALENDAR_WRITE</p> :
          version ? <div>
            <p>{intent.title} · {options.calendars[target]} · {start.replace("T", " ")} · {browserZone} · {intent.duration} мин</p>
            <button type="button" className="button" onClick={() => void act("confirm")}>Подтверждаю создание события без приглашений</button>
          </div> : <button type="button" className="button" disabled={!start} onClick={() => void act("preview")}>Проверить вариант</button>}
      </>}
      {busy && <p role="status">Обрабатываем запрос…</p>}
      {error && <p role="alert">{error}</p>}
      {created && <p role="status">Событие проверено по UID {created}. Обновите календарь через синхронизацию.</p>}
    </fieldset>
  </details>;
}
