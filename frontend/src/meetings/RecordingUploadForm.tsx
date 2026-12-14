import { useId, useState } from "react";
import type { ChangeEvent, FormEvent } from "react";
import { validateRecordingFile } from "./format";
import type { CapabilitiesView, RecordingDraft } from "./types";

interface RecordingUploadFormProps {
  capabilities: CapabilitiesView;
  onSubmit: (draft: RecordingDraft) => void;
  busy?: boolean;
}

/** Upload form prototype: the consent of all participants is mandatory before upload. */
export function RecordingUploadForm({ capabilities, onSubmit, busy = false }: RecordingUploadFormProps) {
  const ids = useId();
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [meetingDate, setMeetingDate] = useState("");
  const [consent, setConsent] = useState(false);

  if (!capabilities.enabled) {
    return <p className="muted">Стенографист не включен на этом сервере.</p>;
  }

  const processorText = capabilities.audio_leaves_infrastructure
    ? `Аудио будет передано на распознавание: ${capabilities.processor ?? "внешний сервис"}.`
    : "Аудио обрабатывается на наших серверах и не передается третьим лицам.";
  const retentionText =
    capabilities.audio_retention_hours === 0
      ? "Запись удаляется сразу после расшифровки."
      : `Запись хранится ${capabilities.audio_retention_hours} ч, затем удаляется.`;

  function handleFile(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null;
    setFile(selected);
    setFileError(selected ? validateRecordingFile(selected, capabilities) : null);
  }

  const ready = file !== null && fileError === null && title.trim().length > 0 && consent && !busy;

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!ready || file === null) return;
    onSubmit({ file, title: title.trim(), meetingDate: meetingDate || null, consentConfirmed: true });
  }

  return (
    <form className="meeting-upload" onSubmit={handleSubmit} noValidate>
      <div className="field">
        <label htmlFor={`${ids}-file`}>Запись встречи</label>
        <input
          id={`${ids}-file`}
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
        <label htmlFor={`${ids}-date`}>Дата встречи</label>
        <input id={`${ids}-date`} type="date" value={meetingDate} onChange={(event) => setMeetingDate(event.target.value)} />
        <p className="muted">Нужна, чтобы понять сроки вроде «до пятницы».</p>
      </div>
      <div className="meeting-consent">
        <p>
          {processorText} {retentionText}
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
