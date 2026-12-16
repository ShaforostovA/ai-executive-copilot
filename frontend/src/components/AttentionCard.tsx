import { Link } from "react-router-dom";
import type { AttentionItem } from "../types";
import { priorityForScore, priorityLabels, sourceTypeLabel } from "../lib/attention";
import { OriginBadge } from "./OriginBadge";

const timestamp = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "medium",
  timeStyle: "short",
});

export function AttentionCard({ item }: { item: AttentionItem }) {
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
      {item.source_title ? <p className="source-title">{item.source_title}</p> : null}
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
      <div className="card-footer">
        <time dateTime={item.source_timestamp}>
          {timestamp.format(new Date(item.source_timestamp))}
        </time>
        <Link to={`/sources/${item.source_id}`}>Открыть источник</Link>
      </div>
    </article>
  );
}
