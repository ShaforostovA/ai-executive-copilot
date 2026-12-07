import { useId, useState } from "react";
import { Link } from "react-router-dom";
import { formatDateTime, providerLabel } from "../lib/integrations";
import { bandInfo, priorityBand } from "../lib/priority";
import type { AttentionItem, SourceDetail } from "../types";
import { OriginBadge } from "./OriginBadge";
import { SourcePreview } from "./SourcePreview";

interface AttentionCardProps {
  item: AttentionItem;
  /** Source detail when it is already loaded (used for the source label only). */
  source?: SourceDetail;
}

export function AttentionCard({ item, source }: AttentionCardProps) {
  const ids = useId();
  const [previewOpen, setPreviewOpen] = useState(false);
  const band = bandInfo(priorityBand(item.score));

  return (
    <article className={`attention-card band-${band.id}`} aria-labelledby={`${ids}-summary`}>
      <div className="card-meta">
        <div className="score-block">
          <span className="score" aria-label={`Оценка важности ${item.score} из 100`}>
            {item.score}
            <small>/100</small>
          </span>
          <span className="score-meter" aria-hidden="true">
            <span style={{ width: `${Math.max(0, Math.min(100, item.score))}%` }} />
          </span>
        </div>
        <div className="card-tags">
          <span className={`band-pill band-pill-${band.id}`}>{band.label}</span>
          <OriginBadge origin={item.data_origin} />
        </div>
      </div>

      <p className="card-label">AI-резюме</p>
      <h3 id={`${ids}-summary`}>{item.summary}</h3>

      <div className="card-reason">
        <span>Почему важно</span>
        <p>{item.importance_reason}</p>
      </div>

      <div className="action-item">
        <span>Предложенное действие</span>
        <strong>{item.next_step}</strong>
      </div>

      <div className="card-footer">
        <div className="card-origin">
          {source ? <span className="source-chip">{providerLabel(source.source_type)}</span> : null}
          <time dateTime={item.source_timestamp}>{formatDateTime(item.source_timestamp)}</time>
        </div>
        <div className="card-links">
          <button
            className="link-button"
            type="button"
            aria-expanded={previewOpen}
            aria-controls={`${ids}-preview`}
            onClick={() => setPreviewOpen((open) => !open)}
          >
            {previewOpen ? "Скрыть сообщение" : "Показать сообщение"}
          </button>
          <Link to={`/sources/${item.source_id}`} state={{ item }}>Открыть источник</Link>
        </div>
      </div>
      {previewOpen ? <SourcePreview item={item} id={`${ids}-preview`} /> : null}
    </article>
  );
}
