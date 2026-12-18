import { useState } from "react";
import { api } from "../lib/api";
import { Link } from "react-router-dom";
import type { AttentionItem } from "../types";
import { priorityForScore, priorityLabels, sourceTypeLabel } from "../lib/attention";
import { OriginBadge } from "./OriginBadge";

const timestamp = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium",
  timeStyle: "short",
});

export function AttentionCard({ item, reload }: { item: AttentionItem; reload?: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  async function save(hidden: boolean, value: string) {
    if (busy) return;
    setBusy(true);
    setError(false);
    try {
      await api.preferences(item.source_id, hidden, value ? Number(value) : null);
      await reload?.();
    } catch { setError(true); }
    finally { setBusy(false); }
  }
  return (
    <article className="attention-card">
      <div className="card-meta">
        <span className="score" aria-label={`Оценка важности ${item.score} из 100`}>
          {item.score}
          <small>/100</small>
        </span>
        <div className="card-badges">
          <span className={`priority-badge priority-${priorityForScore(item.score)}`}>
            {priorityLabels[priorityForScore(item.score)]}
          </span>
          <OriginBadge origin={item.data_origin} />
        </div>
      </div>
      {item.source_type ? <p className="source-type">{sourceTypeLabel(item.source_type)}</p> : null}
      {item.source_title && item.source_title !== item.summary ? <p className="source-title">{item.source_title}</p> : null}
      <h3>{item.summary}</h3>
      <p>{item.importance_reason}</p>
      <div className="action-item">
        <span>Предложенное действие</span>
        <strong>{item.next_step}</strong>
      </div>
      {item.deadline_at || item.deadline_text ? (
        <p className="deadline-note">
          <strong>Срок: </strong>
          {item.deadline_at
            ? timestamp.format(new Date(item.deadline_at))
            : item.deadline_text}
          {item.deadline_timezone ? ` (${item.deadline_timezone})` : ""}
        </p>
      ) : null}
      {reload && <div className="card-footer" aria-busy={busy}>
        <label>Моя оценка
          <select disabled={busy} value={item.manual_score ?? ""}
            onChange={(e) => void save(!!item.hidden, e.target.value)}>
            <option value="">Автоматически</option>
            {[95, 75, 50, 20].map((n) => <option key={n} value={n}>{priorityLabels[priorityForScore(n)]} · {n}</option>)}
            {item.manual_score != null && ![95, 75, 50, 20].includes(item.manual_score) &&
              <option value={item.manual_score}>{item.manual_score}</option>}
          </select>
        </label>
        <button className="button button-secondary button-small" disabled={busy} type="button"
          onClick={() => void save(!item.hidden, String(item.manual_score ?? ""))}>
          {item.hidden ? "Вернуть карточку" : "Скрыть карточку"}
        </button>
        {error && <span role="alert">Не удалось сохранить. Повторите действие.</span>}
      </div>}
      <div className="card-footer">
        <time dateTime={item.source_timestamp}>
          {timestamp.format(new Date(item.source_timestamp))}
        </time>
        <Link to={`/sources/${item.source_id}`}>Открыть источник</Link>
      </div>
    </article>
  );
}
