import {describe,expect,it} from "vitest";
import {instantFor,localStamp,utcOffset,workFields,zonesAt} from "./zones";
describe("Часы пользователя",()=>{
  it("находит города, страны и смещения",()=>{
    const rows=zonesAt(new Date("2026-01-10T12:00Z"));
    expect(rows.length).toBeGreaterThan(500);
    expect(rows[0].group).toBe("Россия");
    const m=rows.find(z=>z.id==="Europe/Moscow")!;
    for(const word of ["москва","moscow","россия","europe","utc+03:00"])expect(m.search).toContain(word);
    expect(rows.find(z=>z.id==="Asia/Kathmandu")?.label).toContain("UTC+05:45");
  });
  it("зависит от сезона и отклоняет неоднозначные часы",()=>{
    expect(utcOffset("Europe/Paris",new Date("2026-07-07T12:00Z")).minutes).toBe(120);
    expect(utcOffset("Europe/Paris",new Date("2026-01-07T12:00Z")).minutes).toBe(60);
    expect(()=>instantFor("2026-03-29T02:30","Europe/Paris")).toThrow();
    expect(()=>instantFor("2026-10-25T02:30","Europe/Paris")).toThrow();
    expect(instantFor("2026-10-25T02:30","Europe/Paris","2026-10-25T01:30Z")).toBe("2026-10-25T01:30:00.000Z");
    const iso=instantFor("2026-10-10T08:30","Asia/Kamchatka");
    expect(iso).toBe("2026-10-09T20:30:00.000Z");
    expect(localStamp(new Date(iso),"Asia/Kamchatka")).toBe("2026-10-10T08:30");
  });
  it("не теряет минуты",()=>expect(workFields("08:30","17:45",[1,6])).toEqual({start:8,end:17,start_minute:30,end_minute:45,weekdays:[1,6]}));
});
