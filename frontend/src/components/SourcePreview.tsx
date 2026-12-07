import { Link } from "react-router-dom";
import { formatDateTime, providerLabel } from "../lib/integrations";
import { useSourceEntry, useSourceStore } from "../sources/useSource";
import type { AttentionItem } from "../types";

const PREVIEW_LIMIT = 400;

/** Inline preview of the stored source message, loaded on demand from GET /sources/{id}. */
export function SourcePreview({ item, id }: { item: AttentionItem; id: string }) {
  const entry = useSourceEntry(item.source_id);
  const store = useSourceStore();

  if (!entry || entry.status === "loading") {
    return (
      <div className="source-preview" id={id} role="status" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        Загружаем исходное сообщение…
      </div>
    );
  }
  if (entry.status === "error") {
    return (
      <div className="source-preview source-preview-error" id={id} role="alert">
        <p>
          {entry.notFound
            ? "Исходное сообщение не найдено или недоступно."
            : `Не удалось загрузить исходное сообщение: ${entry.message}`}
        </p>
        {!entry.notFound ? (
          <button className="button button-secondary button-small" type="button" onClick={() => store.retry(item.source_id)}>
            Повторить
          </button>
        ) : null}
      </div>
    );
  }
  const { source } = entry;
  const truncated = source.content.length > PREVIEW_LIMIT;
  return (
    <div className="source-preview" id={id}>
      <p className="source-preview-meta">
        {providerLabel(source.source_type)} · {formatDateTime(source.source_timestamp)}
      </p>
      <p className="source-preview-title">{source.title}</p>
      <p className="source-preview-content">
        {truncated ? `${source.content.slice(0, PREVIEW_LIMIT).trimEnd()}…` : source.content}
      </p>
      {truncated ? (
        <Link to={`/sources/${source.source_id}`} state={{ item }}>Показать полностью</Link>
      ) : null}
    </div>
  );
}
