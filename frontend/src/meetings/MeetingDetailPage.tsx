import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ErrorState, LoadingState } from "../components/States";
import { ApiError } from "../lib/api";
import { loadFullTranscript, meetingsApi } from "./api";
import { errorLabel, formatDateTime, isActive, retentionLabel, STAGE_LABELS, STATUS_LABELS } from "./format";
import { MinutesEditor } from "./MinutesEditor";
import { TranscriptPanel } from "./TranscriptPanel";
import type { MinutesView, RecordingView, SegmentView, SourceView, TranscriptView } from "./types";
import "./meetings.css";

const POLL_MS = 4000;

function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : "Сервис временно недоступен.";
}

export function MeetingDetailPage() {
  const { recordingId = "" } = useParams();
  const navigate = useNavigate();
  const { hash } = useLocation();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [recording, setRecording] = useState<RecordingView | null>(null);
  const [transcript, setTranscript] = useState<TranscriptView | null>(null);
  const [minutes, setMinutes] = useState<MinutesView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [selection, setSelection] = useState<{ hash: string; id: string } | null>(null);
  const highlighted = selection?.hash === hash ? selection.id
    : hash.startsWith("#segment-") ? hash.slice("#segment-".length) : null;
  const [loadedRevision, setLoadedRevision] = useState(-1);
  const [canRegenerate, setCanRegenerate] = useState(false);

  // The target does not exist until the recording and its transcript have loaded.
  useEffect(() => {
    if (loadedRevision < 0 || !/^#(segment|item)-[\w-]+$/.test(hash)) return;
    const target = document.getElementById(hash.slice(1));
    target?.focus({ preventScroll: true });
    target?.scrollIntoView?.({ block: "center" });
  }, [hash, loadedRevision]);

  useEffect(() => {
    let active = true;
    meetingsApi.capabilities().then(
      (capabilities) => {
        if (active) setCanRegenerate(capabilities.minutes_extractor !== "none");
      },
      () => undefined,
    );
    return () => {
      active = false;
    };
  }, []);

  const loadContent = useCallback(async (id: string) => {
    const [nextTranscript, nextMinutes] = await Promise.all([
      loadFullTranscript(id),
      meetingsApi.minutes(id).catch((reason: unknown) => {
        if (reason instanceof ApiError && reason.status === 409) return null;
        throw reason;
      }),
    ]);
    setTranscript(nextTranscript);
    setMinutes(nextMinutes);
  }, []);

  const load = useCallback(async () => {
    try {
      const next = await meetingsApi.get(recordingId);
      setRecording(next);
      setError(null);
      if (next.status === "READY" && next.transcript_revision !== loadedRevision) {
        await loadContent(recordingId);
        setLoadedRevision(next.transcript_revision);
      }
    } catch (reason) {
      setError(messageOf(reason));
    }
  }, [recordingId, loadedRevision, loadContent]);

  useEffect(() => {
    let active = true;
    meetingsApi.get(recordingId).then(
      (next) => {
        if (!active) return;
        setRecording(next);
        if (next.status === "READY") {
          loadContent(recordingId).then(
            () => {
              if (active) setLoadedRevision(next.transcript_revision);
            },
            (reason: unknown) => {
              if (active) setError(messageOf(reason));
            },
          );
        }
      },
      (reason: unknown) => {
        if (active) setError(messageOf(reason));
      },
    );
    return () => {
      active = false;
    };
  }, [recordingId, loadContent]);

  const active = recording !== null && isActive(recording);
  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [active, load]);

  async function act<T>(operation: () => Promise<T>, after?: (value: T) => void) {
    if (pending) return;
    setPending(true);
    setActionError(null);
    try {
      const value = await operation();
      after?.(value);
    } catch (reason) {
      setActionError(messageOf(reason));
    } finally { setPending(false); }
  }

  function seek(segmentId: string, startMs: number) {
    setSelection({ hash, id: segmentId });
    document.getElementById(`segment-${segmentId}`)?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    const audio = audioRef.current;
    if (audio && recording?.audio_available) {
      audio.currentTime = startMs / 1000;
      void audio.play().catch(() => undefined);
    }
  }

  if (error && !recording) return <ErrorState message={error} onRetry={() => void load()} />;
  if (!recording) return <LoadingState label="Загружаем встречу…" />;

  const id = recording.recording_id;
  return (
    <div className="meeting-detail" aria-busy={pending}>
      {pending && <p role="status">Обрабатываем запрос…</p>}
      <p>
        <Link to="/meetings">← Все встречи</Link>
      </p>
      <header className="integrations-panel meeting-header">
        <div className="section-heading">
          <div>
            <p className="eyebrow">{formatDateTime(recording.meeting_at ?? recording.created_at)}</p>
            <h1>{recording.title}</h1>
          </div>
          <span className={`meeting-status-chip status-${recording.status.toLowerCase()}`}>{STATUS_LABELS[recording.status]}</span>
        </div>
        {recording.mock_transcript ? (
          <p className="meeting-mock-note" role="note">
            Расшифровка синтетическая (mock STT): текст не распознан из записи и служит только для демонстрации.
          </p>
        ) : null}
        {active ? (
          <div aria-live="polite">
            <p>
              {recording.status === "UPLOADING" ? "Файл еще не загружен." : `${STAGE_LABELS[recording.stage]} · ${recording.progress_percent}%`}
            </p>
            <progress max={100} value={recording.progress_percent} aria-label="Ход обработки" />
          </div>
        ) : null}
        {recording.status === "FAILED" ? <p role="alert">Не удалось обработать запись: {errorLabel(recording.error)}.</p> : null}
        {recording.status === "CANCELLED" ? <p>Обработка отменена.</p> : null}
        <p className="muted">{retentionLabel(recording)}</p>
        {recording.audio_available && !active ? (
          <audio ref={audioRef} className="meeting-audio" controls preload="metadata" src={meetingsApi.audioUrl(id)}>
            Ваш браузер не поддерживает воспроизведение аудио.
          </audio>
        ) : null}
        <div className="meeting-actions">
          {recording.can_cancel ? (
            <button className="button button-secondary button-small" type="button" onClick={() => void act(() => meetingsApi.cancel(id), setRecording)}>
              Отменить обработку
            </button>
          ) : null}
          {recording.can_retry ? (
            <button className="button button-secondary button-small" type="button" onClick={() => void act(() => meetingsApi.retry(id), setRecording)}>
              Повторить обработку
            </button>
          ) : null}
          {recording.can_retranscribe ? (
            <button
              className="button button-secondary button-small"
              type="button"
              onClick={() => {
                if (window.confirm("Расшифровать заново? Ссылки протокола на старые фрагменты будут сброшены, ваши подтвержденные пункты сохранятся.")) {
                  void act(() => meetingsApi.retranscribe(id), setRecording);
                }
              }}
            >
              Расшифровать заново
            </button>
          ) : null}
          {recording.status === "READY" ? (
            <>
              <a className="button button-secondary button-small" href={meetingsApi.exportUrl(id, "md")}>
                Экспорт .md
              </a>
              <a className="button button-secondary button-small" href={meetingsApi.exportUrl(id, "txt")}>
                Экспорт .txt
              </a>
            </>
          ) : null}
          {recording.audio_available && !active ? (
            <button
              className="button button-danger-outline button-small"
              type="button"
              onClick={() => {
                if (window.confirm("Удалить аудиофайл? Расшифровка и протокол останутся.")) {
                  void act(() => meetingsApi.removeAudio(id), setRecording);
                }
              }}
            >
              Удалить аудио
            </button>
          ) : null}
          <button
            className="button button-danger button-small"
            type="button"
            onClick={() => {
              if (window.confirm("Удалить встречу полностью: аудио, расшифровку и протокол? Это необратимо.")) {
                void act(() => meetingsApi.remove(id), () => navigate("/meetings", { replace: true }));
              }
            }}
          >
            Удалить встречу
          </button>
        </div>
        {actionError ? (
          <p className="field-error" role="alert">
            {actionError}
          </p>
        ) : null}
      </header>

      {transcript ? (
        <div className="meeting-content">
          {minutes ? (
            <div className="integrations-panel">
              <MinutesEditor
                key={`${minutes.generated_at}:${minutes.summary}`}
                minutes={minutes}
                canRegenerate={canRegenerate}
                selectedSegmentId={highlighted}
                citedItemId={hash.startsWith("#item-") ? hash.slice(6) : undefined}
                onSeekSource={(source: SourceView) => seek(source.segment_id, source.start_ms)}
                onSummary={(summary) => act(() => meetingsApi.editSummary(id, summary), setMinutes)}
                onAdd={(kind, changes) => act(() => meetingsApi.addItem(id, kind, changes), setMinutes)}
                onEdit={(itemId, changes) => act(() => meetingsApi.editItem(id, itemId, changes), setMinutes)}
                onReview={(itemId, verdict) => act(() => meetingsApi.reviewItem(id, itemId, verdict), setMinutes)}
                onDelete={(itemId) => act(() => meetingsApi.deleteItem(id, itemId), setMinutes)}
                onRegenerate={() => act(() => meetingsApi.regenerate(id), setMinutes)}
              />
            </div>
          ) : null}
          <div className="integrations-panel">
            <TranscriptPanel
              transcript={transcript}
              highlighted={highlighted}
              audioAvailable={recording.audio_available}
              onSeek={(segment: SegmentView) => seek(segment.segment_id, segment.start_ms)}
              onEditSegment={(segmentId, text) =>
                act(
                  () => meetingsApi.editSegment(id, segmentId, text),
                  (segment) =>
                    setTranscript((current) =>
                      current ? { ...current, segments: current.segments.map((s) => (s.segment_id === segment.segment_id ? segment : s)) } : current,
                    ),
                )
              }
              onRenameSpeakers={(names) =>
                act(
                  () => meetingsApi.renameSpeakers(id, names),
                  (speakers) => setTranscript((current) => (current ? { ...current, speakers } : current)),
                )
              }
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
