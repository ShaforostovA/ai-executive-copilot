import { useId, useState,useEffect } from "react";
import type { ChangeEvent, FormEvent } from "react";
import {TimeZonePicker} from "../components/TimeZonePicker";
import {instantFor,deviceZone,type Preferences} from "../lib/zones";
import {request} from "../lib/api";
import { validateRecordingFile } from "./format";
import type { CapabilitiesView, RecordingDraft, RetentionPolicy } from "./types";

interface RecordingUploadFormProps {
  capabilities: CapabilitiesView;
  onSubmit: (draft: RecordingDraft) => void;
  busy?: boolean;
}

/** Upload form: processor and audio retention are shown before the mandatory consent. */
export function RecordingUploadForm({ capabilities, onSubmit, busy = false }: RecordingUploadFormProps) {
  const ids = useId();
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [meetingAt, setMeetingAt] = useState("");
  const [zone,setZone]=useState<string>();
  const [dateError,setDateError]=useState("");
  useEffect(()=>{
    let active=true;
    if(capabilities.enabled)request<{preferences:Preferences}>("/api/v1/settings").then(({preferences})=>{if(active)setZone(z=>z??preferences.timezone);}).catch(()=>undefined);
    return ()=>{active=false;};
  },[capabilities.enabled]);
  const [policy, setPolicy] = useState<RetentionPolicy>(capabilities.default_retention_policy);
  const [customHours, setCustomHours] = useState(24);
  const [transfer,setTransfer] = useState(false);
  const [consent, setConsent] = useState(false);

  if (!capabilities.enabled) {
    return <p className="muted">Стенографист не включен на этом сервере.</p>;
  }

  const processorText = capabilities.audio_leaves_infrastructure
    ? `Аудио будет передано на распознавание: ${capabilities.processor ?? "внешний сервис"}.`
    : capabilities.provider === "faster_whisper"
      ? "Аудио обрабатывается локально на сервере приложения и не передается третьим лицам."
      : "Аудио обрабатывается на наших серверах и не передается третьим лицам.";
  const option = capabilities.retention_options.find((item) => item.policy === policy);
  const hours = policy === "custom" ? customHours : (option?.hours ?? 0);
  const retentionText =
    policy === "delete_after_processing"
      ? "Аудио удаляется сразу после обработки; прослушать фрагменты будет нельзя."
      : `Аудио хранится ${hours} ч после обработки для прослушивания, затем удаляется.`;
  const failedText = `При ошибке файл хранится ${capabilities.failed_audio_retention_hours} ч для повторной попытки.`;

  function handleFile(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null;
    setFile(selected);
    setTransfer(false);
    setFileError(selected ? validateRecordingFile(selected, capabilities) : null);
    if (selected && !title) setTitle(selected.name.replace(/\.[^.]+$/, ""));
  }

  const customValid = policy !== "custom" || (customHours >= 1 && customHours <= capabilities.max_retention_hours);
  const ready =
    file !== null && fileError === null && title.trim().length > 0 && consent && (!capabilities.audio_leaves_infrastructure || transfer) && customValid && !busy;

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!ready || file === null) return;
    const selected=zone??deviceZone();
    let instant=null;
    try{if(meetingAt)instant=instantFor(meetingAt,selected);}
    catch{setDateError("В выбранном поясе время пропущено или повторяется из-за перевода часов. Выберите другое время.");return;}
    onSubmit({
      file,
      title: title.trim(),
      meetingAt: instant,
      meetingTimezone: meetingAt ? selected : null,
      retentionPolicy: policy,
      retentionHours: policy === "custom" ? customHours : null,
      consentTextVersion: capabilities.consent_text_version,
    });
  }

  return (
    <form className="meeting-upload" onSubmit={handleSubmit} noValidate>
      {capabilities.minutes_extractor === "none" && <p>Доступна расшифровка с таймкодами. Автоматический протокол и выделение поручений отключены.</p>}
      {capabilities.minutes_extractor === "gigachat" && <p>Текст расшифровки и название встречи будут переданы в GigaChat для подготовки протокола.</p>}
      {capabilities.mock_transcription ? (
        <p className="meeting-mock-note" role="note">
          Демонстрационный режим: расшифровка синтетическая (mock), она не распознает речь из файла.
        </p>
      ) : null}
      <div className="field">
        <label htmlFor={`${ids}-file`}>Запись встречи</label>
        <div className="meeting-file">
          <label className="button button-secondary" htmlFor={`${ids}-file`} aria-hidden="true">Выбрать аудиофайл</label>
          <span>{file?.name ?? "Файл не выбран"}</span>
        </div>
        <input
          id={`${ids}-file`}
          className="visually-hidden"
          type="file"
          accept={capabilities.formats.map((format) => `.${format}`).join(",")}
          onChange={handleFile}
          aria-invalid={fileError ? "true" : undefined}
          aria-describedby={`${ids}-file-hint`}
        />
        <p id={`${ids}-file-hint`} className={fileError ? "field-error" : "muted"} role={fileError ? "alert" : undefined}>
          {fileError ??
            `${capabilities.formats.join(", ").toUpperCase()} · до ${capabilities.max_upload_mb} МБ · до ${capabilities.max_duration_minutes} мин`}
        </p>
      </div>
      <div className="field">
        <label htmlFor={`${ids}-title`}>Название</label>
        <input id={`${ids}-title`} value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} />
      </div>
      <div className="field">
        <label htmlFor={`${ids}-date`}>Дата и время встречи</label>
        <input
          id={`${ids}-date`}
          type="datetime-local"
          value={meetingAt}
          onChange={(event) => {setMeetingAt(event.target.value);setDateError("");}}
        />
        {meetingAt&&<TimeZonePicker label="Часовой пояс записи" value={zone??deviceZone()} onChange={v=>{setZone(v);setDateError("");}}/>}
        {dateError&&<span role="alert">{dateError}</span>}
        <p className="muted">Нужна, чтобы понять сроки вроде «до пятницы». Без даты срок останется текстом.</p>
      </div>
      <fieldset className="field meeting-retention">
        <legend>Хранение аудио</legend>
        {capabilities.retention_options.map((item) => (
          <label className="retention-option" key={item.policy}>
            <input
              type="radio"
              name={`${ids}-retention`}
              value={item.policy}
              checked={policy === item.policy}
              onChange={() => setPolicy(item.policy)}
            />
            <span>{item.policy === "keep_for_playback" && item.hours === 72
              ? "Хранить 72 часа для прослушивания"
              : item.label}</span>
          </label>
        ))}
        {policy === "custom" ? (
          <label className="meeting-hours">
            Часов:{" "}
            <input
              type="number"
              min={1}
              max={capabilities.max_retention_hours}
              value={customHours}
              onChange={(event) => setCustomHours(Number(event.target.value))}
              aria-invalid={customValid ? undefined : "true"}
            />
          </label>
        ) : null}
      </fieldset>
      <div className="meeting-consent">
          {capabilities.audio_leaves_infrastructure && <label><input type="checkbox" checked={transfer} onChange={(e)=>setTransfer(e.target.checked)} /> Разрешаю передачу этой записи в {capabilities.processor} и расход лимита распознавания</label>}
        <p>
          {processorText} {retentionText} {failedText}
        </p>
        <label>
          <input type="checkbox" checked={consent} onChange={(event) => setConsent(event.target.checked)} /> Все участники
          уведомлены о записи и согласны на ее расшифровку
        </label>
      </div>
      <button className="button button-primary" type="submit" disabled={!ready}>
        {busy ? "Загрузка…" : "Загрузить и расшифровать"}
      </button>
    </form>
  );
}
