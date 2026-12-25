import { useEffect, useRef, useState } from "react";
import { postJson, request } from "../lib/api";
import { clock,localStamp,instantFor,cityName,defaultDays,workFields,type Preferences } from "../lib/zones";
import { TimeZonePicker, WorkDays } from "./TimeZonePicker";

interface Intent { title: string; first: string; last: string; duration: number }
interface Options {
  options: string[]; calendars: Record<string, string>; write: boolean;
  version?: string; synced: string;
}

const path = "/api/v1/calendar/planner/";
export function Planner({zone:initialZone}:{zone:string}) {
  const [selectedZone,setZone]=useState<string>();
  const zone=selectedZone??initialZone;
  const localTime=(value:string)=>localStamp(new Date(value),zone);
  const preferred=useRef<string>("");
  const [days,setDays]=useState(defaultDays);
  const edited = useRef(false);
  const [profileError, setProfileError] = useState(false);
  const [text, setText] = useState("");
  const [intent, setIntent] = useState<Intent>(() => ({
    title: "", first: localStamp(new Date(),zone).slice(0,10), last: localStamp(new Date(Date.now()+604800000),zone).slice(0,10), duration: 30,
  }));
  const [buffer, setBuffer] = useState(10);
  const [workStart, setWorkStart] = useState("09:00");
  const [workEnd, setWorkEnd] = useState("18:00");
  useEffect(() => {
    let current = true;
    request<{preferences:Preferences}>("/api/v1/settings")
      .then(({preferences}) => {
        if (!current || edited.current) return;
        if (preferences.start !== undefined && preferences.end !== undefined) {
          setWorkStart(clock(preferences.start,preferences.start_minute));
          setWorkEnd(clock(preferences.end,preferences.end_minute));
        }
        if (preferences.weekdays) setDays(preferences.weekdays);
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
  function reset() { setZone(z=>z??zone); edited.current = true; setVersion(""); setError(""); setCreated(""); }
  const span=(Date.parse(intent.last)-Date.parse(intent.first))/86400000;
  const invalidRange=!(span>=0&&span<=30);
  const invalidMinutes=![intent.duration,buffer].every(Number.isInteger)||intent.duration<15||intent.duration>240||buffer<0||buffer>60;
  async function act(step: "intent" | "options" | "preview" | "confirm") {
    if (busy) return;
    setBusy(true);
    reset();
    try {
      const {start:work_start,end:work_end,...minutes}=workFields(workStart,workEnd,days);
      const body = { ...intent, zone, buffer, work_start, work_end, ...minutes };
      if (step === "intent") {
        setOptions(undefined);
        setIntent(await postJson<Intent>(path + step, { text, zone }));
      } else if (step === "options") {
        setOptions(undefined);
        const result = await postJson<Options>(path + step, body);
        setOptions(result);
        preferred.current=result.options[0]; setStart(result.options.length ? localTime(result.options[0]) : "");
        setTarget(Object.keys(result.calendars)[0]);
      } else if (step === "preview") {
        const result = await postJson<Options>(path + step, {
          ...body, start: instantFor(start,zone,preferred.current), calendar_id: target,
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
      <legend>Время встречи · {cityName(zone)}</legend>
      <TimeZonePicker label="Часовой пояс встречи" value={zone} onChange={value=>{reset();setOptions(undefined);setZone(value);}}/>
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
        <label>Начало рабочего дня<input type="time" required value={workStart} onChange={e=>setWorkStart(e.target.value)}/></label>
        <label>Конец рабочего дня<input type="time" required value={workEnd} onChange={e=>setWorkEnd(e.target.value)}/></label>
      </div>
      <WorkDays value={days} onChange={d=>{setDays(d);setOptions(undefined);}}/>
      {invalidRange&&<p role="alert">Выберите даты по порядку, не более 31 дня включительно.</p>}
      {invalidMinutes&&<p role="alert">Укажите длительность от 15 до 240 минут и перерыв от 0 до 60 минут.</p>}
      {!intent.title.trim()&&<small>Для подбора времени укажите цель встречи.</small>}
      {workEnd <= workStart && <p role="alert">Конец рабочего дня должен быть позже начала.</p>}
      <button className="button" type="button" disabled={invalidRange || invalidMinutes || !intent.title.trim() || !days.length || !workStart || !workEnd || workEnd <= workStart} onClick={() => void act("options")}>Подобрать время</button>
      {options && <>
        <p>Синхронизация {new Date(options.synced).toLocaleString("ru",{timeZone:zone,timeZoneName:"short"})}. Занятость участников неизвестна. Приглашения не отправляются.</p>
        {!options.options.length && <p>Нет свободных вариантов</p>}
        <div className="planner-fields">
          {options.options.map((value) => <button key={value} className="button button-secondary" type="button"
            onClick={() => { reset(); preferred.current=value; setStart(localTime(value)); }}>{new Date(value).toLocaleString("ru",{timeZone:zone,timeZoneName:"short"})}</button>)}
          <label>Начало<input type="datetime-local" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label>Куда записать<select value={target} onChange={(e) => setTarget(e.target.value)}>
            {Object.entries(options.calendars).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
          </select></label>
        </div>
        {!options.write ? <p>Запись отключена администратором</p> :
          version ? <div>
            <p>{intent.title} · {options.calendars[target]} · {start.replace("T", " ")} · {cityName(zone)} · {intent.duration} мин</p>
            <button type="button" className="button" onClick={() => void act("confirm")}>Подтверждаю создание события без приглашений</button>
          </div> : <button type="button" className="button" disabled={!start} onClick={() => void act("preview")}>Проверить вариант</button>}
      </>}
      {busy && <p role="status">Обрабатываем запрос…</p>}
      {error && <p role="alert">{error}</p>}
      {created && <p role="status">Встреча создана и проверена в календаре. Обновите календарь через синхронизацию.</p>}
    </fieldset>
  </details>;
}
