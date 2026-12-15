import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ErrorState, LoadingState } from "../components/States";
import { ApiError } from "../lib/api";
import { meetingsApi, uploadContent } from "./api";
import type { UploadHandle } from "./api";
import { formatDateTime, isActive, STAGE_LABELS, STATUS_LABELS } from "./format";
import { RecordingUploadForm } from "./RecordingUploadForm";
import type { CapabilitiesView, RecordingDraft, RecordingView } from "./types";
import "./meetings.css";

const POLL_MS = 5000;

function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : "Сервис временно недоступен.";
}

export function MeetingsPage() {
  const [capabilities, setCapabilities] = useState<CapabilitiesView | null>(null);
  const [recordings, setRecordings] = useState<RecordingView[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const uploadRef = useRef<UploadHandle | null>(null);

  const apply = useCallback((caps: CapabilitiesView, list: { items: RecordingView[]; next_cursor: string | null }) => {
    setCapabilities(caps);
    setRecordings(list.items);
    setNextCursor(list.next_cursor);
    setLoadError(null);
  }, []);

  const load = useCallback(
    () =>
      Promise.all([meetingsApi.capabilities(), meetingsApi.list()]).then(
        ([caps, list]) => apply(caps, list),
        (error: unknown) => setLoadError(messageOf(error)),
      ),
    [apply],
  );

  useEffect(() => {
    let active = true;
    Promise.all([meetingsApi.capabilities(), meetingsApi.list()]).then(
      ([caps, list]) => {
        if (active) apply(caps, list);
      },
      (error: unknown) => {
        if (active) setLoadError(messageOf(error));
      },
    );
    const upload = uploadRef;
    return () => {
      active = false;
      upload.current?.abort();
    };
  }, [apply]);

  const polling = recordings.some(isActive);
  useEffect(() => {
    if (!polling) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [polling, load]);

  async function loadMore() {
    if (!nextCursor) return;
    try {
      const page = await meetingsApi.list(nextCursor);
      setRecordings((current) => [...current, ...page.items]);
      setNextCursor(page.next_cursor);
    } catch (error) {
      setLoadError(messageOf(error));
    }
  }

  async function submit(draft: RecordingDraft) {
    setUploadError(null);
    setUploadProgress(0);
    let created: string | null = null;
    try {
      const response = await meetingsApi.create(draft);
      created = response.recording.recording_id;
      const handle = uploadContent(response.upload_url, draft.file, setUploadProgress);
      uploadRef.current = handle;
      await handle.promise;
    } catch (error) {
      setUploadError(messageOf(error));
      if (created) await meetingsApi.cancel(created).catch(() => undefined);
    } finally {
      uploadRef.current = null;
      setUploadProgress(null);
      await load();
    }
  }

  if (loadError && !capabilities) return <ErrorState message={loadError} onRetry={() => void load()} />;
  if (!capabilities) return <LoadingState label="Загружаем встречи…" />;

  return (
    <div className="meetings-layout">
      <section className="integrations-panel" aria-labelledby="meetings-upload-title">
        <div className="section-heading">
          <h1 id="meetings-upload-title">Стенографист встреч</h1>
          {capabilities.mock_transcription ? <span className="badge badge-demo">MOCK</span> : null}
        </div>
        <RecordingUploadForm capabilities={capabilities} onSubmit={(draft) => void submit(draft)} busy={uploadProgress !== null} />
        {uploadProgress !== null ? (
          <div className="meeting-upload-progress" role="status" aria-live="polite">
            <progress max={1} value={uploadProgress} aria-label="Загрузка файла" /> {Math.round(uploadProgress * 100)}%
            <button className="button button-secondary button-small" type="button" onClick={() => uploadRef.current?.abort()}>
              Отменить
            </button>
          </div>
        ) : null}
        {uploadError ? (
          <p className="field-error" role="alert">
            {uploadError}
          </p>
        ) : null}
        {capabilities.used_storage_mb !== null ? (
          <p className="muted">
            Хранилище: {capabilities.used_storage_mb} из {capabilities.owner_quota_mb} МБ
          </p>
        ) : null}
      </section>

      <section className="integrations-panel" aria-labelledby="meetings-list-title">
        <h2 id="meetings-list-title">Записи</h2>
        {loadError ? <p className="field-error" role="alert">{loadError}</p> : null}
        {recordings.length === 0 ? (
          <p className="muted">Записей пока нет.</p>
        ) : (
          <ul className="meeting-list">
            {recordings.map((recording) => (
              <li key={recording.recording_id}>
                <Link to={`/meetings/${recording.recording_id}`}>{recording.title}</Link>
                <span className={`meeting-status-chip status-${recording.status.toLowerCase()}`}>
                  {STATUS_LABELS[recording.status]}
                </span>
                {recording.mock_transcript ? <span className="badge badge-demo">MOCK</span> : null}
                <span className="muted">
                  {formatDateTime(recording.meeting_at ?? recording.created_at)}
                  {isActive(recording) && recording.status !== "UPLOADING"
                    ? ` · ${STAGE_LABELS[recording.stage]} ${recording.progress_percent}%`
                    : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
        {nextCursor ? (
          <button className="button button-secondary" type="button" onClick={() => void loadMore()}>
            Показать еще
          </button>
        ) : null}
      </section>
    </div>
  );
}
