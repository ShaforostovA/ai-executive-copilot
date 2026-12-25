import catalog from "./iana.json";

const data: Record<string,string[]> = catalog;
const regions:Record<string,string> = {Europe:"Европа",Asia:"Азия",America:"Америка",Africa:"Африка",Antarctica:"Антарктида",Pacific:"Тихий океан",Atlantic:"Атлантика",Indian:"Индийский океан",Australia:"Австралия",Arctic:"Арктика"};
const ru = new Intl.DisplayNames("ru", {type:"region"});
const en = new Intl.DisplayNames("en", {type:"region"});
export const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
export function supported(zone:string) {
  try {new Intl.DateTimeFormat("en",{timeZone:zone});return true;} catch {return false;}
}
export function localStamp(instant: Date, zone:string){
  return new Intl.DateTimeFormat("sv-SE",{timeZone:zone,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).format(instant).replace(" ","T");
}
export function utcOffset(zone:string,instant:Date){
  const stamp=localStamp(instant,zone);
  const minutes=Math.round((Date.parse(stamp+"Z")-Math.floor(+instant/60000)*60000)/60000);
  const n=Math.abs(minutes);
  return {minutes,label:"UTC"+(minutes<0?"-":"+")+clock(Math.floor(n/60),n%60)};
}
export function instantFor(stamp:string,zone:string,preferred?:string){
  if(preferred && localStamp(new Date(preferred),zone)===stamp)return new Date(preferred).toISOString();
  const wall=Date.parse(stamp+"Z");
  if(!Number.isFinite(wall)) throw new Error("Проверьте дату и время.");
  const offsets=new Set([-1,0,1].map(day=>utcOffset(zone,new Date(wall+day*86400000)).minutes));
  const options=Array.from(offsets,m=>new Date(wall-m*60000)).filter(d=>localStamp(d,zone)===stamp);
  if(options.length!==1) throw new Error("Из-за перевода часов это время пропущено или встречается дважды. Выберите другое время.");
  return options[0].toISOString();
}
export function clock(hour:number,minute=0){return String(hour).padStart(2,"0")+":"+String(minute).padStart(2,"0");}
export const cityName=(zone:string)=>zone==="Asia/Kamchatka"?"Камчатка":data[zone]?.[0]??zone.replaceAll("_"," ");
export const normalize=(text:string)=>text.toLowerCase().replaceAll("ё","е").replaceAll("−","-").replaceAll("_"," ").trim();
const areas:Record<string,string>={
  Yekaterinburg:"Урал Ural Екатеринбург", Omsk:"Сибирь Siberia", Novosibirsk:"Сибирь Siberia", Irkutsk:"Сибирь Siberia", Tomsk:"Сибирь Siberia", Barnaul:"Алтай Сибирь Siberia", Krasnoyarsk:"Сибирь Siberia",
  Vladivostok:"Приморье Дальний Восток Far East", Yakutsk:"Якутия Дальний Восток Far East", Kamchatka:"Камчатский край Дальний Восток Far East", Magadan:"Дальний Восток Far East", Moscow:"Московская область Санкт-Петербург Saint Petersburg St Petersburg",
};
export function zonesAt(now:Date){
  return Object.entries(data).map(([id,[city,code,canonical]])=>{
    const alias=canonical!==id && id!=="UTC";
    const region=regions[id.split("/")[0]]??"";
    const country=code?ru.of(code):"";
    const available=supported(id);
    const offset=available?utcOffset(id,now):{label:"обновите браузер",minutes:9999};
    const group=code==="RU"?"Россия":alias?"Другие названия":region||"Прочие";
    const label=cityName(id)+(code && code!=="RU"?" · "+country:"")+" ("+offset.label+")"+(alias?" · "+id:"");
    const search=normalize([label,id,city,region,canonical,areas[canonical?.split("/").pop()??""]??"",country,code?en.of(code):"",offset.label.replace(":",""),offset.label.replace("UTC+0","UTC+").replace("UTC-0","UTC-")].join(" "));
    return {id,label,search,group,available,minutes:offset.minutes};
  }).sort((a,b)=>a.group===b.group?a.minutes-b.minutes||a.label.localeCompare(b.label,"ru"):a.group==="Россия"?-1:b.group==="Россия"?1:a.group.localeCompare(b.group,"ru"));
}
export type Preferences={timezone?:string;start?:number;end?:number;start_minute?:number;end_minute?:number;weekdays?:number[];step?:number;consent?:boolean};
export const defaultDays=[0,1,2,3,4];
export function workFields(start:string,end:string,weekdays:number[]){
  const [a,start_minute]=start.split(":").map(Number);
  const [b,end_minute]=end.split(":").map(Number);
  return {start:a,end:b,start_minute,end_minute,weekdays};
}
