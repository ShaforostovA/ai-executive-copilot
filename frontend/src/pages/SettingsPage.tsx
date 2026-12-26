import { useCallback, useEffect, useRef, useState } from "react";
import { TimeZonePicker, WorkDays } from "../components/TimeZonePicker";
import { cityName,clock,defaultDays,workFields,type Preferences } from "../lib/zones";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { request, putJson } from "../lib/api";
import "./settings.css";

import {YandexSources} from "./IntegrationsPage";
import {TelegramIntegrationCard} from "../telegram/TelegramIntegrationCard";
import {formatDateTime} from "../lib/integrations";

const services:Record<string,[string,string[]]>={
 mail:["Яндекс Почта",["mail","mail_auto"]],
 calendar:["Яндекс Календарь",["calendar","calendar_auto"]],
 telegram:["Telegram",["telegram","notifications","morning","evening"]],
 gigachat:["GigaChat",["external","mail_ai","calendar_ai","planner","assistant"]],
 memory:["Qdrant и поиск",["vectors","memory","search"]],
 speech:["Распознавание речи",["speech","local","minutes","actions"]],
 jobs:["Фоновые задачи",["mail_auto","calendar_auto","notifications","morning","evening"]]
};
const personal:Record<string,string>={mail:"yandex_email",calendar:"yandex_calendar",telegram:"telegram"};
const operations:Record<string,string>={connect:"Сохранение подключения",disconnect:"Отключение",verify:"Проверка доступа",selection:"Выбор календарей",sync:"Синхронизация",confirm:"Подтверждение связи",reject:"Отказ от привязки","link-token":"Получение кода привязки",toggle:"Разрешение модуля",credential:"Изменение ключа",provider:"Выбор провайдера",pause:"Личный доступ",probe:"Тест провайдера",access:"Доступ пользователя",role:"Смена роли",create:"Создание пользователя",wizard:"Мастер настройки",organization:"Организация",profile:"Личные настройки",password:"Смена пароля",consent:"Согласие",revoke:"Закрытие сеансов"};
const problems:Record<string,string>={400:"Проверьте параметры подключения.",403:"Проверьте права, разрешение модуля и согласие.",409:"Проверьте зависимости, ограничения и текущие операции.",422:"Проверьте введённые данные.",429:"Достигнут лимит запросов. Повторите позже.",502:"Проверьте логин и пароль приложения.",503:"Проверьте доступность службы и ресурсы."};
const endpoint="/api/v1/settings";
const tabs: Record<string,string>={general:"Общие настройки", users:"Пользователи и доступ", integrations:"Интеграции", ai:"Искусственный интеллект", modules:"Функциональные модули", resources:"Ресурсы сервера", jobs:"Фоновые задачи", storage:"Хранение данных", security:"Безопасность", log:"Журнал событий", wizard:"Мастер настройки"};
const roles:Record<string,string>={system:"Системный администратор",organization:"Администратор организации",user:"Пользователь"};
const labels:Record<string,string>={text:"Генерация текста",embedding:"Векторизация",stt:"Распознавание речи",disabled:"Выключено",gigachat:"GigaChat",e5_small:"multilingual-e5-small",compute:"Вычислительный узел",speechkit:"Яндекс SpeechKit",faster_whisper:"Локальный faster-whisper"};
type Module={usable?:boolean;checked_at?:string;check?:string;resource_hint?:string;key:string;title:string;description:string;status:string;enabled:boolean;paused:boolean;blocked:boolean;hint:string;verdict:string|null;api:string;deps:string[];paid:boolean;limits:{cpu:number;disk:number;ram:number}|null};
type Settings={current_user?:string;last_sync?:Record<string,string>;test_available:boolean;credentials:string[];role:string;managed:boolean;organization:string;preferences:Preferences;connected?:string[];members:{email:string;active:boolean;role:string;id:string}[];events:{time:string;action:string;actor:string|null;foreign?:boolean}[];modules:Module[];choices:Record<string,string[]>;providers:Record<string,string>;sessions:number};
type Metrics={tasks:Record<string,string>;profile:string;host:null|{timestamp:number;cpus:number;cpu:number;average:number;peak:number;history:number[];memory:number;available:number;disk:number;disk_free:number;swap:number;swap_free:number;paused_until:number};queues:Record<string,number>;postgres:string;qdrant:string;text_model:string|null;embedding:string|null;stt:string;api_cgroup:Record<string,string>;reserve:number;disk_reserve:number};
const steps=[["Организация","general"],["Личные настройки","general"],["Ресурсы сервера","resources"],["Яндекс Почта","integrations"],["Яндекс Календарь","integrations"],["GigaChat","ai"],["Telegram","integrations"],["Векторизация","ai"],["Распознавание речи","ai"],["Уведомления и расписания","jobs"],["Проверка готовности","summary"]];
const descriptions=[
 "Укажите название, которое увидят участники вашей организации.",
 "Выберите местное время и дни, когда вы проводите встречи и получаете обычные уведомления.",
 "Проверьте доступную память и состояние служб перед включением дополнительных возможностей.",
 "Подключите почтовый ящик для чтения входящих писем. Потребуется пароль приложения Яндекса.",
 "Выберите календари для поиска свободного времени. Запись встреч требует отдельного подтверждения.",
 "Выберите сервис текстового анализа. Сохранение ключа не отправляет платный запрос.",
 "Привяжите личный чат к учётной записи, чтобы получать уведомления.",
 "Выберите способ обработки документов для смыслового поиска. Смена модели может потребовать перестройки индекса.",
 "Выберите способ расшифровки записей. Внешняя обработка требует отдельного согласия.",
 "Настройте фоновые обновления и время получения сводок.",
 "Проверьте, какие функции доступны сейчас. К каждому шагу можно вернуться."
];
const serviceNames:Record<string,string>={running:"Работает",active:"Работает",disabled:"Выключено",unavailable:"Недоступно",idle:"Ожидание",ready:"Готово",ok:"Доступно",stopped:"Остановлено",error:"Ошибка",unknown:"Нет данных",allowed:"Достаточно по расчёту",blocked:"Включение заблокировано",warning:"Повышенная нагрузка"};
const statusLabel=(value:string)=>serviceNames[value?.toLowerCase()]??value;
function ResourcePanel({compact=false}:{compact?:boolean}){
 const [metrics,setMetrics]=useState<Metrics|null>(null);
 const [error,setError]=useState(false);
 useEffect(()=>{
  let stopped=false; let timer:number;
  async function load(){
   try {const value=await request<Metrics>(endpoint+"/resources"); if(!stopped){setMetrics(value);setError(false);}}
   catch {if(!stopped)setError(true);}
   finally{if(!stopped) timer=window.setTimeout(load,10000);}
  }
  void load();return ()=>{stopped=true;clearTimeout(timer);};
 },[]);
 if(error)return <p role="alert">Метрики недоступны. Повтор через 10 секунд.</p>;
 if(!metrics)return <p className="settings-busy" role="status">Проверяем сервер…</p>;
 const h=metrics.host;
 if(compact)return <span>PostgreSQL · {statusLabel(metrics.postgres)}. {h? h.paused_until>h.timestamp?"Фоновые задачи приостановлены":h.available<256||h.disk_free<metrics.disk_reserve?"Мало свободных ресурсов":"Доступно памяти "+h.available+" МиБ":"Нет данных о ресурсах"}</span>;
 return <><h3>Сервер · {metrics.profile.toUpperCase()}</h3>
 {h?<><p>Проверено {new Date(h.timestamp*1000).toLocaleTimeString("ru")} · {h.cpus} CPU</p>
 {(h.available<256||h.disk_free<metrics.disk_reserve)&&<strong role="alert">Недостаточный резерв памяти или места на диске. Проверьте очередь и архивы.</strong>}
 {h.paused_until>h.timestamp&&<strong role="alert">Фоновые операции приостановлены из-за нагрузки.</strong>}
 <div className="settings-grid">{[["CPU",h.cpu,100,"%"],["RAM",h.memory-h.available,h.memory,"MiB"],["Swap",h.swap-h.swap_free,h.swap,"MiB"],["Диск",h.disk-h.disk_free,h.disk,"MiB"]].map(([label,used,total,unit])=><article key={label}><strong>{label}</strong>
 <p>{used} / {total} {unit}</p><progress aria-label={String(label)} value={Number(used)} max={Number(total)||1}/>
 {label!=="CPU"&&<small>Свободно {Number(total)-Number(used)} MiB</small>}</article>)}</div>
 <p>CPU в среднем {h.average}% · пик {h.peak}%</p>
 <svg role="img" aria-label="Последние замеры загрузки CPU" viewBox="0 0 300 48" className="cpu-chart"><polyline fill="none" stroke="#146c4e" strokeWidth="2" points={h.history.map((v,i)=>[i*27,47-v*.45].join(",")).join(" ")}/></svg>
 <p>Резерв ОС {metrics.reserve} MiB · диска {metrics.disk_reserve} MiB</p></>:<p role="alert">Нет свежего отчёта хоста. Проверьте службу copilot-metrics. Тяжёлые операции заблокированы.</p>}
 <h3>Службы и очереди</h3><p>PostgreSQL · {statusLabel(metrics.postgres)} / Qdrant · {statusLabel(metrics.qdrant)}</p>
 <p>Слот обработки · {metrics.queues.busy ? "занят":"свободен"}. Распознавание · {metrics.queues.running} в работе, {metrics.queues.speech} в очереди. Индексация · {metrics.queues.vector_active} в работе, {metrics.queues.indexing} в очереди. Уведомления · {metrics.queues.sending} в работе, {metrics.queues.delivery} в очереди.</p>
 <p>Планировщики API · почта {statusLabel(metrics.tasks.mail)}, календарь {statusLabel(metrics.tasks.calendar)}, индекс {statusLabel(metrics.tasks.index)}, обслуживание {statusLabel(metrics.tasks.maintenance)}.</p>
 <p>Подключения к БД · обработка аудио {metrics.queues.stt_connections}, бот {metrics.queues.bot_connections}, доставка {metrics.queues.delivery_connections}. Число подключений само по себе не подтверждает исправность сервиса.</p>
 <p>Конфигурация сервера · {metrics.text_model??"Генерация выключена"} / {metrics.embedding??"Векторизация выключена"} / {labels[metrics.stt]??metrics.stt}. Запросов AI сегодня · {metrics.queues.ai_today}</p>
 <details><summary>Контейнер API · cgroup</summary>{Object.entries(metrics.api_cgroup).map(([k,v])=><p key={k}>{k} · {v}</p>)}</details></>;
}

export function SettingsPage(){
 const {user,expireSession}=useAuth();
 const [params,setParams]=useSearchParams();
 const [data,setData]=useState<Settings|null>(null);
 const [notice,setNotice]=useState("");
 const [failed,setFailed]=useState("");
 const [service,setService]=useState("mail");
 const [query,setQuery]=useState("");
 const [outcome,setOutcome]=useState("");
 const [busy,setBusy]=useState(false);
 const pending=useRef(false);
 const [draft,setDraft]=useState<Preferences>({});
 const [org,setOrg]=useState<string>();
 const [from,setFrom]=useState<string>();
 const [until,setUntil]=useState<string>();
 useEffect(()=>{
  let active=true;
  request<Settings>(endpoint).then(d=>{if(active)setData(d);}).catch(e=>{if(active){if(e.status===401)expireSession();setFailed(e.message);}});
  return ()=>{active=false;};
 },[expireSession]);
 const save=useCallback(async (change:Record<string,unknown>,question?:string)=>{
  if(pending.current|| (question&&!window.confirm(question)))return;
  pending.current=true;setBusy(true);setFailed("");setNotice("");
  try{await putJson(endpoint,{...change,confirmed:Boolean(question)});setData(await request<Settings>(endpoint));setNotice(change.action==="probe"?"GigaChat ответил на тестовый запрос":"Изменения сохранены");return true;}
  catch(e){setFailed(e instanceof Error?e.message:"Не удалось сохранить");}
  finally{pending.current=false;setBusy(false);}
 },[]);
 if(!data)return failed?<p role="alert">{failed} <button type="button" className="button" onClick={()=>location.reload()}>Повторить</button></p>:<div role="status" className="settings-busy">Загружаем настройки…</div>;
 const {role,preferences:p,modules,managed}=data;
 const system=role==="system";
 async function refresh(){
   setBusy(true);setFailed("");setNotice("");
   try{setData(await request<Settings>(endpoint));setNotice("Состояние и ограничения обновлены");}
   catch{setFailed("Не удалось обновить состояние. Повторите позже.");}
   finally{setBusy(false);}
 }
 function actorName(id:string|null){
   if(!id)return "Система";
   if(id===data?.current_user)return user?.email??"Моя учётная запись";
   return data?.members.find(u=>u.id===id)?.email??(role==="user"?"Моя учётная запись":"Другая учётная запись");
 }
 function actionName(value:string){
   const [key,subject,state]=value.split(".");
   const simple:Record<string,string>={organization:"Название организации",profile:"Личные настройки",revoke:"Завершение других сеансов",create:"Создание пользователя",password:"Смена пароля",wizard:"Переход в мастере настройки","probe.gigachat":"Проверка GigaChat","probe.ok":"GigaChat доступен","probe.error":"Ошибка проверки GigaChat"};
   if(simple[value])return simple[value];
   if(key==="membership")return "Права участника другой организации";
   if(key==="result")return (operations[subject]??"Операция")+" · "+(modules.find(m=>m.key===state)?.title??labels[state]??"Настройки");
   if(key==="throttle")return "Автоматическая пауза · "+(modules.find(m=>m.key===subject)?.title??"Служба");
   if(key==="role")return actorName(subject)+" · "+roles[state];
   if(key==="access")return actorName(subject)+(state==="True"?" · доступ открыт":" · доступ закрыт");
   if(key==="consent")return subject==="True"?"Разрешена облачная обработка":"Отозвано согласие на облачную обработку";
   const name=labels[subject]??modules.find(m=>m.key===subject)?.title??"Функция";
   if(key==="provider")return name+" · "+(labels[state]??"Смена провайдера");
   if(key==="credential")return name+(state==="True"?" · ключ сохранён":" · ключ удалён");
   if(key==="pause")return name+(state==="True"?" · приостановлено":" · возобновлено");
   if(key==="toggle")return name+(state==="True"?" · разрешено":" · выключено");
   return "Изменение системных настроек";
 }
 const allowed=Object.keys(tabs).filter(k=>system||!["wizard","resources"].includes(k));
 const requested=params.get("tab")??"general";
 const tab=allowed.includes(requested)?requested:"general";
 const wizard=tab==="wizard";
 const step=Math.min(p.step??0,10);
 const panel=wizard?steps[step][1]:tab;
 const zone=draft.timezone??p.timezone??"Europe/Moscow";
 const start=from??clock(p.start??9,p.start_minute);
 const end=until??clock(p.end??18,p.end_minute);
 const days=draft.weekdays??p.weekdays??defaultDays;
 const profileValid=start&&end&&start<end&&days.length>0;
 const provider=({5:"text",7:"embedding",8:"stt"} as Record<number,string>)[step];
 const integration=({3:"yandex_email",4:"yandex_calendar",6:"telegram"} as Record<number,string>)[step];
 const readyState=(i:number)=>{
   if(i===0)return data.organization;
   if(i===1)return p.timezone?cityName(p.timezone)+" · "+clock(p.start??9,p.start_minute)+"–"+clock(p.end??18,p.end_minute):"Используются начальные настройки";
   if(i===2)return panel==="summary"?<ResourcePanel compact/>:"Проверка служб и свободного места";
   const key=({3:"yandex_email",4:"yandex_calendar",6:"telegram"} as Record<number,string>)[i];
   if(key)return data.connected?.includes(key)?"Подключено":"Не подключено";
   const kind=({5:"text",7:"embedding",8:"stt"} as Record<number,string>)[i];
   if(kind){const v=data.providers[kind];return (labels[v]??"Не выбрано")+(["gigachat","speechkit"].includes(v)&&!data.credentials.includes(v)?" · проверьте ключ на сервере":"");}
   const relevant=i===9?modules.filter(m=>m.key.endsWith("_auto")||["notifications","morning","evening"].includes(m.key)):modules;
   return "Доступно функций: "+relevant.filter(m=>["Разрешено","Ограниченная производительность"].includes(m.status)).length+" из "+relevant.length;
 };
 async function go(next:number,skip=false){
    let change:Record<string,unknown>={action:"wizard",step:next};
    let question:string|undefined;
    if(!skip&&step===0)change={...change,action:"organization",value:org??data!.organization};
    if(!skip&&step===1)change={...change,action:"profile",value:zone,...workFields(start,end,days)};
    const field=document.querySelector<HTMLInputElement>("#wizard-key");
    if(!skip&&field?.value){
      if(!field.reportValidity())return;
      question="Сохранить новый ключ в зашифрованном виде?";
      change={...change,action:"credential",key:step===5?"gigachat":"speechkit",password:field.value,enabled:true};
    }
    if(await save(change,question)){
      if(next===11)setParams({tab:"general"});
      window.scrollTo({top:0});
    }
 }

 const moduleKey=wizard?({3:"mail",4:"calendar",5:"external",6:"telegram",7:"vectors",8:"speech"} as Record<number,string>)[step]:undefined;
 const center=panel==="integrations"&&!wizard;
 const aiCenter=center&&["gigachat","memory","speech"].includes(service);
 const memberModule=modules.find(m=>m.key===service);
 const personalKey=personal[service];
 const lastCheck=data.events.find(e=>e.actor===data.current_user&&(
   e.action.startsWith("result.verify."+service+".")||
   service==="gigachat"&&["probe.error","probe.ok"].includes(e.action)
 ));
 const guidance:Record<string,string>={
   mail:"Используйте пароль приложения для Почты и разрешите IMAP в Яндексе. Сначала сохраните подключение, затем проверьте доступ и запустите чтение.",
   calendar:"Создайте отдельный пароль приложения для Календаря. Проверьте CalDAV, выберите календари и запустите синхронизацию. Профиль чтения не позволяет создавать встречи в Яндексе.",
   telegram:"Для реальной привязки нужен подготовленный Telegram-бот и работающий обработчик. Никому не передавайте код привязки.",
   gigachat:"Для генерации нужны серверное разрешение GigaChat, лимит запросов, ключ и согласие на обработку. Тест расходует бюджет.",
   memory:"Администратор подготавливает Qdrant и совместимую векторизацию. После включения памяти проверьте доступность хранилища в разделе служб.",
   speech:"Нужен подготовленный обработчик выбранного провайдера. Для SpeechKit необходимы ключ и дневные лимиты. Локальные модели требуют вычислительного узла.",
   jobs:"Разрешите каждый планировщик на сервере и отдельно подтвердите фоновое чтение в личном аккаунте."
 };
 const history=data.events.map(e=>{
   const [key,,,code]=e.action.split(".");
   const error=key==="result"&&code!=="200"||e.action==="probe.error";
   const state=error?"Ошибка":key==="throttle"?"Пауза":e.action==="probe.gigachat"?"Начато":"Выполнено";
   const reason=error?problems[code]??"Проверьте подключение и настройки провайдера.":key==="throttle"?"Недостаточно свободных ресурсов или нет свежих метрик.":"";
   return {date:formatDateTime(e.time,p.timezone),actor:e.foreign?"Другая организация":actorName(e.actor),action:actionName(e.action),state,reason};
 }).filter(e=>(!outcome||e.state===outcome)&&Object.values(e).join(" ").toLowerCase().includes(query.toLowerCase().trim()));
 const list=center?modules.filter(m=>services[service][1].includes(m.key)):moduleKey?modules.filter(m=>m.key===moduleKey):panel==="jobs"?modules.filter(m=>m.key.endsWith("_auto")||["notifications","morning","evening"].includes(m.key)):modules;
 return <section className="setup">
 <p className="eyebrow">{data.organization} · {roles[role]}</p>
 <h1>Настройки</h1>
 <div className="setup-layout">
 <nav aria-label="Разделы настроек">{allowed.map(k=><Link aria-current={tab===k?"page":undefined} key={k} to={"?tab="+k} onClick={()=>{setNotice("");setFailed("");}}>{tabs[k]}</Link>)}</nav>
 <div>
 <h2>{wizard?steps[step][0]:tabs[tab]}</h2>
 <div role="status" className="setup-feedback">{busy?"Сохраняем…":notice}{failed&&<span role="alert">{failed}</span>}</div>
 <fieldset disabled={busy} key={tab+step}>
 {wizard&&<article><label>Шаг {step+1} из 11<progress value={step+1} max={11}/></label>
 <p>{descriptions[step]}</p><span className="setup-pill">{readyState(step)}</span></article>}
 {panel==="general"&&<>
 {role!=="user"&&(!wizard||step===0)&&<form id="organization-form" onSubmit={e=>{e.preventDefault();if(wizard)void go(1);else void save({action:"organization",value:org??data.organization});}}>
 <label>Название организации<input name="name" required maxLength={200} value={org??data.organization} onChange={e=>setOrg(e.target.value)}/></label>{!wizard&&<button className="button">Сохранить название</button>}</form>}
 {(!wizard||step===1)&&<form id="profile-form" onSubmit={e=>{e.preventDefault();if(!profileValid)return;if(wizard)void go(2);else void save({action:"profile",value:zone,...workFields(start,end,days)});}}>
 <TimeZonePicker value={zone} onChange={timezone=>setDraft({...draft,timezone})}/>
 <div className="settings-grid"><label>Начало дня<input name="start" type="time" required value={start} onChange={e=>setFrom(e.target.value)}/></label><label>Конец дня<input name="end" type="time" required value={end} onChange={e=>setUntil(e.target.value)}/></label></div>
 {start>=end&&<p role="alert">Конец рабочего дня должен быть позже начала.</p>}
 <WorkDays value={days} onChange={weekdays=>setDraft({...draft,weekdays})}/>
 <small>Обычные уведомления вне расписания откладываются. Срочные напоминания и время дайджестов настраиваются отдельно.</small>
 {!wizard&&<button disabled={!profileValid} className="button button-primary">Сохранить настройки</button>}</form>}
 {system&&!wizard&&<button className="button" onClick={async()=>{if(p.step===11&&!await save({action:"wizard",step:0}))return;setParams({tab:"wizard"});}}>Открыть мастер настройки</button>}</>}
 {panel==="users"&&<><p>{user?.email} · {roles[role]}</p>{role!=="user"&&<>
 <form onSubmit={e=>{e.preventDefault();const form=e.currentTarget;const f=new FormData(form);void save({action:"create",value:f.get("mail"),password:f.get("password")}).then(ok=>{if(ok)form.reset();});}}>
 <label>Email нового пользователя<input type="email" name="mail" autoComplete="off" required/></label><label>Начальный пароль<input autoComplete="new-password" name="password" type="password" required minLength={12}/></label><button className="button">Создать пользователя</button></form>
 {data.members.map(u=><article key={u.id}><strong>{u.email}</strong><p>{roles[u.role]} · {u.active?"Доступ открыт":"Доступ закрыт"}</p>
 {u.id!==user?.user_id&&u.role!=="system"&&(system||u.role==="user")&&<div className="setup-row"><button className="button" onClick={()=>void save({action:"access",target:u.id,enabled:!u.active},"Изменить доступ и завершить сеансы пользователя?")}>{u.active?"Заблокировать":"Разблокировать"}</button>
 {system&&<button className="button" onClick={()=>void save({action:"role",target:u.id,value:u.role==="organization"?"user":"organization"},"Изменить роль пользователя?")}>{u.role==="organization"?"Снять полномочия":"Назначить администратором организации"}</button>}</div>}</article>)}</>}</>}

 {wizard&&integration&&<article><Link className="button" to={"/integrations?setup="+integration}>Настроить · {steps[step][0]}</Link><p>После подключения вернитесь к текущему шагу мастера.</p></article>}
 {center&&<><article>
 <label>Сервис<select value={service} onChange={e=>{setService(e.target.value);setNotice("");setFailed("");}}>{Object.entries(services).map(([k,[name]])=><option key={k} value={k}>{name}</option>)}</select></label>
 <button type="button" className="button button-secondary" onClick={()=>void refresh()}>Обновить состояние</button>
 <p>Проверяются настройки и ограничения. Проверка личного доступа запускается отдельно.</p>
 <p>{guidance[service]}</p>
 {lastCheck&&<p>Последняя проверка доступа · {formatDateTime(lastCheck.time,p.timezone)} · {lastCheck.action==="probe.ok"||lastCheck.action.endsWith(".200")?"Успешно":problems[lastCheck.action.split(".").at(-1)??""]??"Ошибка провайдера"}</p>}
 {personalKey&&<><h3>Моё подключение</h3>
 {service!=="telegram"&&<p>{data.connected?.includes(personalKey)?"Подключено":"Подключение не подтверждено"}{data.last_sync?.[personalKey]&&" · последняя синхронизация "+formatDateTime(data.last_sync[personalKey],p.timezone)}</p>}
 {memberModule?.usable||!managed||data.connected?.includes(personalKey)?<div key={service} className="integrations-page">{service==="telegram"?<TelegramIntegrationCard/>:<YandexSources only={personalKey} onChanged={refresh}/>}</div>:<p>Сначала разрешите модуль на сервере и в своём аккаунте. {memberModule?.hint}</p>}</>}
 {service==="jobs"&&<Link to="/notifications">Настроить личное расписание уведомлений</Link>}
 {system&&["jobs","memory"].includes(service)&&<ResourcePanel/>}</article>
 <h3>{system?"Настройки сервера и личный доступ":"Доступные мне функции"}</h3></>}
 {(panel==="ai"||aiCenter)&&<>
 {system&&managed&&(!center||service==="gigachat")&&(!wizard||step===5)&&<article><h3>Проверка GigaChat</h3>
 {data.test_available?<button type="button" className="button" disabled={busy} onClick={()=>void save({action:"probe",key:"gigachat"},"Отправить один платный запрос GigaChat с фразой «Проверка подключения»? Ответ ограничен 32 токенами. Тест доступен один раз в сутки на организацию.")}>Отправить платный тест</button>:<p>Для платного теста настройте сервер и ключ, выберите GigaChat, разрешите внешние AI-провайдеры и подтвердите передачу данных.</p>}</article>}
 {wizard&&managed&&(step===5||step===8&&data.providers.stt==="speechkit")&&<article><label>Новый ключ · {step===5?"GigaChat":"Яндекс SpeechKit"}<input id="wizard-key" type="password" autoComplete="new-password" minLength={12} maxLength={4096}/></label><small>Оставьте пустым, чтобы сохранить текущий ключ. При пропуске введённый секрет очищается.</small></article>}
 {system&&managed&&!wizard&&["gigachat","speechkit"].filter(k=>!center||k===(service==="speech"?"speechkit":"gigachat")).map(k=><CredentialForm key={k} k={k} exists={data.credentials.includes(k)} save={save}/>)}
 {system&&<article><p>Выбор не запускает платные операции. Ключи и модель должны быть подготовлены на сервере. {(!wizard||step===7)&&"Смена векторизации требует совместимого индекса и отдельного решения о переиндексации."}</p>
 {Object.entries(data.choices).filter(([k])=>center?k===({memory:"embedding",gigachat:"text",speech:"stt"} as Record<string,string>)[service]:!wizard||k===provider).map(([k,choices])=><label key={k}>{labels[k]}<select disabled={!managed} value={data.providers[k]} onChange={e=>void save({action:"provider",key:k,value:e.target.value},"Изменить провайдера? Прежде чем включать модуль, проверьте параметры сервера.")}>{choices.map(v=><option key={v} value={v}>{labels[v]}</option>)}</select></label>)}</article>}
 {(!wizard||step===5)&&<article><p>Облачным сервисам могут передаваться текст источников, запросы и расшифровки. Перед отправкой аудио требуется отдельное согласие на запись. Возможна оплата по тарифу провайдера.</p>
 {managed?<label className="setup-check"><input type="checkbox" checked={Boolean(p.consent)} onChange={e=>void save({action:"consent",enabled:e.target.checked},e.target.checked?"Разрешить передачу данных разрешённым внешним AI-сервисам и использование их лимитов?":undefined)}/> Разрешаю облачную обработку своих данных</label>:<p>Профиль управляется на сервере.</p>}
 <Link to="?tab=modules">Проверить доступные функции</Link></article>}</>}
 {(center||moduleKey||panel==="modules"||panel==="jobs")&&<>
 {panel==="jobs"&&<Link to={wizard?"/notifications?setup=wizard":"/notifications"}>Расписание и каналы уведомлений</Link>}
 <div className="settings-grid">{list.map(m=><article key={m.key}>
 <h3>{m.title}</h3><span className="setup-pill">{m.status}</span><p>{m.description}</p>
 {m.checked_at&&<p><small>Проверка настроек · {formatDateTime(m.checked_at,p.timezone)} · {m.check}</small></p>}
 <small>Зависимости · {m.deps.join(", ")||"нет"}<br/>Сервис · {labels[m.api]??m.api} {m.paid&&" · возможна оплата"}</small>
 {system&&<><p>{m.limits?"Лимит профиля · RAM "+m.limits.ram+" MiB · CPU "+m.limits.cpu+"% · диск "+m.limits.disk+" MiB":"RAM, CPU и диск · нет проверенных замеров"}</p><small>Ресурсы · {m.verdict&&statusLabel(m.verdict)} · {m.resource_hint??m.hint}{m.resource_hint&&m.hint!==m.resource_hint&&<strong> · {m.hint}</strong>}</small></>}
 {!system&&m.hint&&<p>{m.hint}</p>}
 {managed&&system&&<label className="setup-check"><input type="checkbox" role="switch" checked={m.enabled} disabled={!m.enabled&&m.blocked} onChange={e=>void save({action:"toggle",key:m.key,enabled:e.target.checked},e.target.checked?[m.resource_hint,m.hint].filter(Boolean).join(" ")+" Разрешить модуль для организации и других пользователей сервера?":"Отключить модуль и зависимые функции на всём сервере?")}/> Разрешено на сервере</label>}
 {managed&&m.enabled&&<label className="setup-check"><input type="checkbox" checked={!m.paused} onChange={e=>void save({action:"pause",key:m.key,enabled:!e.target.checked},m.key.endsWith("_auto")&&e.target.checked?"Разрешить фоновое чтение данных этого подключения по расписанию?":undefined)}/> Использовать в моём аккаунте</label>}
 {!center&&!wizard&&m.status==="Требуется подключение"&&<Link to="/integrations">Настроить</Link>}</article>)}</div></>}
 {panel==="resources"&&system&&<ResourcePanel/>}
 {panel==="storage"&&<article><p>Срок хранения аудио выбирается для каждой записи. В карточке встречи можно удалить аудиофайл отдельно от протокола или удалить встречу целиком.</p><Link to="/meetings">Управлять записями</Link></article>}
 {panel==="security"&&<><article>Активных сеансов · {data.sessions}<p><button className="button" onClick={()=>void save({action:"revoke"},"Завершить все сеансы, кроме текущего?")}>Выйти на других устройствах</button></p></article>
 <form onSubmit={e=>{e.preventDefault();const form=e.currentTarget;const f=new FormData(form);void save({action:"password",current:f.get("current"),password:f.get("password")}).then(ok=>{if(ok)form.reset();});}}>
 <label>Текущий пароль<input type="password" autoComplete="current-password" name="current" required/></label>
 <label>Новый пароль<input type="password" autoComplete="new-password" name="password" required minLength={12}/></label>
 <button className="button">Сменить пароль и закрыть другие сеансы</button></form></>}
 {panel==="log"&&<><article><p>Последние 50 событий в пределах вашего доступа.</p>
 <label>Поиск в журнале<input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Пользователь, действие, сервис или дата"/></label>
 <label>Результат<select value={outcome} onChange={e=>setOutcome(e.target.value)}><option value="">Все результаты</option>{["Выполнено","Ошибка","Пауза","Начато"].map(s=><option key={s}>{s}</option>)}</select></label>
 <button className="button" onClick={()=>void refresh()}>Обновить журнал</button></article>
 {history.length?history.map((e,i)=><article key={i}><time>{e.date}</time> · {e.actor}<p>{e.action}</p><strong>{e.state}</strong> {e.reason}</article>):<p role="status">{data.events.length?"Совпадений нет":"Событий пока нет"}</p>}</>}
 {panel==="summary"&&<article><h3>Готовность системы</h3>{steps.slice(0,10).map(([name],i)=><p key={name}><button className="button button-secondary" onClick={()=>void go(i,true)}>{name}</button> · {readyState(i)}</p>)}<Link to="?tab=modules">Состояние всех функций</Link></article>}
 {wizard&&<div className="setup-row">
 {step>0&&<button className="button" onClick={()=>void go(step-1,step===1)}>Назад</button>}
 {step>=3&&step<10&&<button className="button" onClick={()=>void go(step+1,true)}>Пропустить</button>}
 {step<2?<button type="submit" form={step?"profile-form":"organization-form"} className="button button-primary" disabled={step===1&&!profileValid}>Далее</button>:<button className="button button-primary" onClick={()=>void go(step+1)}>{step===10?"Завершить":"Далее"}</button>}</div>}
 </fieldset></div></div></section>;
}

function CredentialForm({k,exists,save}:{k:string;exists:boolean;save:(change:Record<string,unknown>,question:string)=>Promise<unknown>}) {
 return <form onSubmit={e=>{e.preventDefault();const password=new FormData(e.currentTarget).get("secret");const form=e.currentTarget;void save({action:"credential",key:k,password,enabled:true},"Сохранить новый ключ в зашифрованном виде?").then(ok=>{if(ok)form.reset();});}}>
 <label>{labels[k]} · {exists?"ключ сохранён":"нет ключа в хранилище"}<input name="secret" type="password" autoComplete="new-password" minLength={12} required placeholder="Новый ключ"/></label>
 <div className="setup-row"><button className="button">Сохранить ключ</button>{exists&&<button type="button" className="button" onClick={()=>void save({action:"credential",key:k},"Удалить ключ из хранилища? В кабинете провайдера отзовите его отдельно.")}>Удалить ключ</button>}</div>
 </form>;
}
