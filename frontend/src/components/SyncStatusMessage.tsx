import type { SyncState } from "../integrations/useYandexSync";
import { OperationError } from "./OperationError";

export function SyncStatusMessage({ state, dashboardNote }: { state: SyncState; dashboardNote?: string }) {
  if (state.phase === "idle") return null;
  if (state.phase === "running") {
    return (
      <div className="notice" role="status" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        Синхронизация… Новые письма проходят AI-анализ, это может занять до минуты.
      </div>
    );
  }
  if (state.phase === "error") return <OperationError error={state.error} />;
  const { imported_messages: imported, analyzed_messages: analyzed, last_uid: lastUid } = state.result;
  return (
    <div className="notice notice-success" role="status" aria-live="polite">
      <strong>Синхронизация завершена</strong>
      {imported === 0 && analyzed === 0 ? (
        <p>Новых писем нет.</p>
      ) : (
        <p className="sync-counters">
          <span>Импортировано писем: <strong>{imported}</strong></span>
          <span>Проанализировано AI: <strong>{analyzed}</strong></span>
        </p>
      )}
      <p className="muted small">Последний обработанный UID: {lastUid}</p>
      {dashboardNote ? <p className="small">{dashboardNote}</p> : null}
    </div>
  );
}
