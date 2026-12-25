import { useEffect, useId, useMemo, useState } from "react";
import { deviceZone, normalize, supported, zonesAt } from "../lib/zones";
import "./timezone.css";

let cache:{minute:number;rows:ReturnType<typeof zonesAt>}|undefined;
function options(minute:number) {
  if(cache?.minute!==minute)cache={minute,rows:zonesAt(new Date(minute*60000))};
  return cache.rows;
}

export function TimeZonePicker({value,onChange,disabled=false,label="Часовой пояс"}:{value:string;onChange:(zone:string)=>void;disabled?:boolean;label?:string}){
 const id=useId();
 const [query,setQuery]=useState("");
 const [now,setNow]=useState(()=>Date.now());
 const [error,setError]=useState("");
 useEffect(()=>{const timer=setInterval(()=>setNow(Date.now()),10000);return()=>clearInterval(timer);},[]);
 const minute=Math.floor(now/60000);
 const groups=useMemo(()=>{
   const words=normalize(query).split(/\s+/);
   const map=new Map<string,ReturnType<typeof zonesAt>>();
   for(const row of options(minute)){
     if(!words.every(word=>row.search.includes(word)))continue;
     if(!map.has(row.group))map.set(row.group,[]);
     map.get(row.group)!.push(row);
   }
   return map;
 },[minute,query]);
 const known=Array.from(groups.values()).some(rows=>rows.some(row=>row.id===value));
 function choose(zone:string){setError("");setQuery("");onChange(zone);}
 function detect(){
   const zone=deviceZone();
   if(!options(minute).some(o=>o.id===zone&&o.available)){setError("Пояс устройства неизвестен. Выберите город.");return;}
   choose(zone);
 }
 return <div className="zone-picker">
  <label htmlFor={id}>{label}</label>
  <input type="search" aria-label="Поиск по городу, региону или UTC" placeholder="Город, регион или UTC+03:00" value={query} disabled={disabled}
   onKeyDown={e=>{if(e.key==="Enter"){e.preventDefault();document.getElementById(id)?.focus();}}} onChange={e=>setQuery(e.target.value)}/>
  <select id={id} value={value} disabled={disabled} onChange={e=>choose(e.target.value)}>
   {!known&&<option value={value}>{value} · текущий выбор</option>}
   {Array.from(groups,([title,rows])=><optgroup label={title} key={title}>{rows.map(row=><option key={row.id} disabled={!row.available} value={row.id}>{row.label}</option>)}</optgroup>)}
  </select>
  {!groups.size&&<small role="status">Ничего не найдено. Измените запрос.</small>}
  <div className="zone-meta"><button type="button" className="button button-secondary" disabled={disabled} onClick={detect}>Определить автоматически</button>
  <span>{supported(value)?"Местное время · "+new Date(now).toLocaleString("ru",{timeZone:value,day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"}):"Для этого пояса обновите браузер"}</span></div>
  {error&&<span role="alert">{error}</span>}
 </div>;
}

export function WorkDays({value,onChange}:{value:number[];onChange:(days:number[])=>void}){
 return <div className="workdays" role="group" aria-label="Рабочие дни"><strong>Рабочие дни</strong>
 {["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map((day,i)=><label key={day}><input type="checkbox" checked={value.includes(i)} onChange={e=>onChange(e.target.checked?[...value,i].sort():value.filter(v=>v!==i))}/>{day}</label>)}
 {!value.length&&<span role="alert">Выберите хотя бы один рабочий день.</span>}</div>;
}
