import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { request, putJson } from "../lib/api";
import "./settings.css";

const endpoint="/api/v1/settings";
const tabs: Record<string,string>={general:"Общие настройки", users:"Пользователи и доступ", integrations:"Интеграции", ai:"Искусственный интеллект", modules:"Функциональные модули", resources:"Ресурсы сервера", jobs:"Фоновые задачи", storage:"Хранение данных", security:"Безопасность", log:"Журнал событий", wizard:"Мастер настройки"};
const roles:Record<string,string>={system:"Системный администратор",organization:"Администратор организации",user:"Пользователь"};
const labels:Record<string,string>={text:"Генерация текста",embedding:"Векторизация",stt:"Распознавание речи",disabled:"Выключено",gigachat:"GigaChat",e5_small:"multilingual-e5-small",compute:"Вычислительный узел",speechkit:"Яндекс SpeechKit",faster_whisper:"Локальный faster-whisper"};
type Module={key:string;title:string;description:string;status:string;enabled:boolean;paused:boolean;blocked:boolean;hint:string;verdict:string|null;api:string;deps:string[];paid:boolean;limits:{cpu:number;disk:number;ram:number}|null};
type Settings={test_available:boolean;credentials:string[];role:string;managed:boolean;organization:string;preferences:{timezone?:string;start?:number;end?:number;step?:number;consent?:boolean};members:{email:string;active:boolean;role:string;id:string}[];events:{time:string;action:string;actor:string}[];modules:Module[];choices:Record<string,string[]>;providers:Record<string,string>;sessions:number};
type Metrics={tasks:Record<string,string>;profile:string;host:null|{timestamp:number;cpus:number;cpu:number;average:number;peak:number;history:number[];memory:number;available:number;disk:number;disk_free:number;swap:number;swap_free:number;paused_until:number};queues:Record<string,number>;postgres:string;qdrant:string;text_model:string|null;embedding:string|null;stt:string;api_cgroup:Record<string,string>;reserve:number;disk_reserve:number};
const steps=[["Организация","general"],["Личные настройки","general"],["Ресурсы сервера","resources"],["Яндекс Почта","integrations"],["Яндекс Календарь","integrations"],["GigaChat","ai"],["Telegram","integrations"],["Векторизация","ai"],["Распознавание речи","ai"],["Уведомления и расписания","jobs"],["Проверка готовности","modules"]];
function ResourcePanel(){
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
 <h3>Службы и очереди</h3><p>PostgreSQL · {metrics.postgres} / Qdrant · {metrics.qdrant}</p>
 <p>Слот обработки · {metrics.queues.busy ? "занят":"свободен"}. Распознавание · {metrics.queues.running} в работе, {metrics.queues.speech} в очереди. Индексация · {metrics.queues.vector_active} в работе, {metrics.queues.indexing} в очереди. Уведомления · {metrics.queues.sending} в работе, {metrics.queues.delivery} в очереди.</p>
 <p>Планировщики API · почта {metrics.tasks.mail}, календарь {metrics.tasks.calendar}, индекс {metrics.tasks.index}, обслуживание {metrics.tasks.maintenance}.</p>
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
 const [busy,setBusy]=useState(false);
 const pending=useRef(false);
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
 const allowed=Object.keys(tabs).filter(k=>system||!["wizard","resources"].includes(k));
 const requested=params.get("tab")??"general";
 const tab=allowed.includes(requested)?requested:"general";
 const wizard=tab==="wizard";
 const step=Math.min(p.step??0,10);
 const panel=wizard?steps[step][1]:tab;
 const list=panel==="jobs"?modules.filter(m=>m.key.endsWith("_auto")||["notifications","morning","evening"].includes(m.key)):modules;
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
 <div className="setup-row">
 <button className="button" disabled={!step} onClick={()=>void save({action:"wizard",step:step-1})}>Назад</button>
 {step<10&&<button className="button" onClick={()=>void save({action:"wizard",step:step+1})}>Пропустить</button>}
 <button className="button button-primary" onClick={async()=>{if(await save({action:"wizard",step:step+1})&&step===10)setParams({tab:"general"});}}>{step===10?"Завершить":"Далее"}</button></div>
 {step===10&&<p>Разрешено модулей · {modules.filter(m=>m.enabled).length} из {modules.length}. Перед работой проверьте подключение источников.</p>}</article>}
 {panel==="general"&&<>
 {role!=="user"&&<form onSubmit={e=>{e.preventDefault();void save({action:"organization",value:new FormData(e.currentTarget).get("name")});}}>
 <label>Название организации<input name="name" required maxLength={200} defaultValue={data.organization}/></label><button className="button">Сохранить название</button></form>}
 <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);void save({action:"profile",value:f.get("zone"),start:Number(f.get("start")),end:Number(f.get("end"))});}}>
 <label>Часовой пояс<input required name="zone" defaultValue={p.timezone??"Europe/Moscow"}/></label>
 <div className="settings-grid"><label>Начало дня<input name="start" type="number" required min={0} max={22} defaultValue={p.start??9}/></label><label>Конец дня<input name="end" type="number" required min={1} max={23} defaultValue={p.end??18}/></label></div>
 <button className="button button-primary">Сохранить настройки</button></form>
 {system&&!wizard&&<button className="button" onClick={async()=>{if(p.step===11&&!await save({action:"wizard",step:0}))return;setParams({tab:"wizard"});}}>Открыть мастер настройки</button>}</>}
 {panel==="users"&&<><p>{user?.email} · {roles[role]}</p>{role!=="user"&&<>
 <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);e.currentTarget.reset();void save({action:"create",value:f.get("mail"),password:f.get("password")});}}>
 <label>Email нового пользователя<input type="email" name="mail" autoComplete="off" required/></label><label>Начальный пароль<input autoComplete="new-password" name="password" type="password" required minLength={12}/></label><button className="button">Создать пользователя</button></form>
 {data.members.map(u=><article key={u.id}><strong>{u.email}</strong><p>{roles[u.role]} · {u.active?"Доступ открыт":"Доступ закрыт"}</p>
 {u.id!==user?.user_id&&u.role!=="system"&&(system||u.role==="user")&&<div className="setup-row"><button className="button" onClick={()=>void save({action:"access",target:u.id,enabled:!u.active},"Изменить доступ и завершить сеансы пользователя?")}>{u.active?"Заблокировать":"Разблокировать"}</button>
 {system&&<button className="button" onClick={()=>void save({action:"role",target:u.id,value:u.role==="organization"?"user":"organization"},"Изменить роль пользователя?")}>{u.role==="organization"?"Снять полномочия":"Назначить администратором организации"}</button>}</div>}</article>)}</>}</>}

 {panel==="integrations"&&<article><p>Почта, календарь и Telegram подключаются отдельно для каждого пользователя.</p><Link to="/integrations">Подключить или проверить сервисы</Link> · <Link to="?tab=modules">Разрешения модулей</Link></article>}
 {panel==="ai"&&<>
 {system&&managed&&<article><h3>Проверка GigaChat</h3>
 {data.test_available?<button type="button" className="button" disabled={busy} onClick={()=>void save({action:"probe",key:"gigachat"},"Отправить один платный запрос GigaChat с фразой «Проверка подключения»? Ответ ограничен 32 токенами. Тест доступен один раз в сутки на организацию.")}>Отправить платный тест</button>:<p>Для платного теста настройте сервер и ключ, выберите GigaChat, разрешите внешние AI-провайдеры и подтвердите передачу данных.</p>}</article>}
 {system&&managed&&["gigachat","speechkit"].map(k=><CredentialForm key={k} k={k} exists={data.credentials.includes(k)} save={save}/>)}
 {system&&<article><p>Выбор не запускает платные операции. Ключи и модель должны быть подготовлены на сервере. Смена векторизации требует совместимого индекса и отдельного решения о переиндексации.</p>
 {Object.entries(data.choices).map(([k,choices])=><label key={k}>{labels[k]}<select disabled={!managed} value={data.providers[k]} onChange={e=>void save({action:"provider",key:k,value:e.target.value},"Изменить провайдера? Прежде чем включать модуль, проверьте параметры сервера.")}>{choices.map(v=><option key={v} value={v}>{labels[v]}</option>)}</select></label>)}</article>}
 <article><p>Облачным сервисам могут передаваться текст источников, запросы и расшифровки. Перед отправкой аудио требуется отдельное согласие на запись. Возможна оплата по тарифу провайдера.</p>
 {managed?<label className="setup-check"><input type="checkbox" checked={Boolean(p.consent)} onChange={e=>void save({action:"consent",enabled:e.target.checked},e.target.checked?"Разрешить передачу данных разрешённым внешним AI-сервисам и использование их лимитов?":undefined)}/> Разрешаю облачную обработку своих данных</label>:<p>Профиль управляется на сервере.</p>}
 <Link to="?tab=modules">Проверить доступные функции</Link></article></>}
 {(panel==="modules"||panel==="jobs")&&<>
 {panel==="jobs"&&<Link to="/notifications">Расписание и каналы уведомлений</Link>}
 <div className="settings-grid">{list.map(m=><article key={m.key}>
 <h3>{m.title}</h3><span className="setup-pill">{m.status}</span><p>{m.description}</p>
 <small>Зависимости · {m.deps.join(", ")||"нет"}<br/>Сервис · {labels[m.api]??m.api} {m.paid&&" · возможна оплата"}</small>
 {system&&<><p>{m.limits?"RAM "+m.limits.ram+" MiB · CPU "+m.limits.cpu+"% · диск "+m.limits.disk+" MiB":"RAM, CPU и диск · нет проверенных замеров"}</p><small>{m.verdict} · {m.hint}</small></>}
 {!system&&m.hint&&<p>{m.hint}</p>}
 {managed&&system&&<label className="setup-check"><input type="checkbox" role="switch" checked={m.enabled} disabled={!m.enabled&&m.blocked} onChange={e=>void save({action:"toggle",key:m.key,enabled:e.target.checked},e.target.checked?m.hint+" Разрешить модуль для организации и других пользователей сервера?":"Отключить модуль и зависимые функции на всём сервере?")}/> Разрешено на сервере</label>}
 {managed&&m.enabled&&<label className="setup-check"><input type="checkbox" checked={!m.paused} onChange={e=>void save({action:"pause",key:m.key,enabled:!e.target.checked})}/> Использовать в моём аккаунте</label>}
 {m.status==="Требуется подключение"&&<Link to="/integrations">Настроить</Link>}</article>)}</div></>}
 {panel==="resources"&&system&&<ResourcePanel/>}
 {panel==="storage"&&<article><p>Срок хранения аудио выбирается для каждой записи. В карточке встречи можно удалить аудиофайл отдельно от протокола или удалить встречу целиком.</p><Link to="/meetings">Управлять записями</Link></article>}
 {panel==="security"&&<><article>Активных сеансов · {data.sessions}<p><button className="button" onClick={()=>void save({action:"revoke"},"Завершить все сеансы, кроме текущего?")}>Выйти на других устройствах</button></p></article>
 <form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);e.currentTarget.reset();void save({action:"password",current:f.get("current"),password:f.get("password")});}}>
 <label>Текущий пароль<input type="password" autoComplete="current-password" name="current" required/></label>
 <label>Новый пароль<input type="password" autoComplete="new-password" name="password" required minLength={12}/></label>
 <button className="button">Сменить пароль и закрыть другие сеансы</button></form></>}
 {panel==="log"&&<article>{data.events.length?data.events.map((e,i)=><p key={i}><time>{new Date(e.time).toLocaleString("ru")}</time> · {e.action}<br/><small>{e.actor}</small></p>):"Событий пока нет"}</article>}
 </fieldset></div></div></section>;
}

function CredentialForm({k,exists,save}:{k:string;exists:boolean;save:(change:Record<string,unknown>,question:string)=>Promise<unknown>}) {
 return <form onSubmit={e=>{e.preventDefault();const password=new FormData(e.currentTarget).get("secret");e.currentTarget.reset();void save({action:"credential",key:k,password,enabled:true},"Сохранить новый ключ в зашифрованном виде?");}}>
 <label>{labels[k]} · {exists?"ключ сохранён":"нет ключа в хранилище"}<input name="secret" type="password" autoComplete="new-password" minLength={12} required placeholder="Новый ключ"/></label>
 <div className="setup-row"><button className="button">Сохранить ключ</button>{exists&&<button type="button" className="button" onClick={()=>void save({action:"credential",key:k},"Удалить ключ из хранилища? В кабинете провайдера отзовите его отдельно.")}>Удалить ключ</button>}</div>
 </form>;
}
