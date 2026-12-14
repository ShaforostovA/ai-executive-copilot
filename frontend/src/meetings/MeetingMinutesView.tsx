import { useState } from "react";
import { assigneeLabel, dueLabel, formatTimestamp, speakerName, STAGE_LABELS } from "./format";
import type { MinutesView, RecordingView, TranscriptView } from "./types";

interface MeetingMinutesViewProps {
  recording: RecordingView;
  transcript: TranscriptView | null;
  minutes: MinutesView | null;
}

function SourceLinks({ indexes, onSelect }: { indexes: number[]; onSelect: (index: number) => void }) {
  if (indexes.length === 0) return <span className="muted">не подтверждено фрагментом</span>;
  return (
    <>
      {indexes.map((index) => (
        <button key={index} type="button" className="link-button" onClick={() => onSelect(index)}>
          фрагмент {index + 1}
        </button>
      ))}
    </>
  );
}

/** Read-only prototype of the minutes page: protocol first, transcript with timestamps below. */
export function MeetingMinutesView({ recording, transcript, minutes }: MeetingMinutesViewProps) {
  const [highlighted, setHighlighted] = useState<number | null>(null);

  function select(index: number) {
    setHighlighted(index);
    document.getElementById(`segment-${index}`)?.scrollIntoView?.({ behavior: "smooth", block: "center" });
  }

  if (recording.status !== "READY") {
    return (
      <section className="meeting-status" aria-live="polite">
        <h2>{recording.title}</h2>
        {recording.status === "FAILED" ? (
          <p role="alert">Не удалось обработать запись ({recording.error ?? "неизвестная ошибка"}).</p>
        ) : recording.status === "CANCELLED" ? (
          <p>Обработка отменена.</p>
        ) : (
          <>
            <p>
              {STAGE_LABELS[recording.stage]} · {recording.progress_percent}%
            </p>
            <progress max={100} value={recording.progress_percent} aria-label="Ход обработки" />
          </>
        )}
      </section>
    );
  }

  const speakers = transcript?.speakers ?? [];
  return (
    <article className="meeting-minutes">
      <header>
        <p className="eyebrow">Протокол встречи</p>
        <h2>{recording.title}</h2>
        {minutes ? <p>{minutes.summary}</p> : <p className="muted">Протокол не сформирован.</p>}
      </header>

      {minutes ? (
        <>
          <section aria-labelledby="minutes-decisions">
            <h3 id="minutes-decisions">Решения</h3>
            {minutes.decisions.length === 0 ? (
              <p className="muted">Решений не зафиксировано.</p>
            ) : (
              <ul>
                {minutes.decisions.map((decision, position) => (
                  <li key={position}>
                    {decision.text} <SourceLinks indexes={decision.source_segments} onSelect={select} />
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="minutes-actions">
            <h3 id="minutes-actions">Поручения</h3>
            {minutes.action_items.length === 0 ? (
              <p className="muted">Поручений не зафиксировано.</p>
            ) : (
              <table className="minutes-table">
                <thead>
                  <tr>
                    <th scope="col">Поручение</th>
                    <th scope="col">Ответственный</th>
                    <th scope="col">Срок</th>
                    <th scope="col">Источник</th>
                  </tr>
                </thead>
                <tbody>
                  {minutes.action_items.map((item, position) => (
                    <tr key={position}>
                      <td>{item.text}</td>
                      <td className={item.assignee ? undefined : "muted"}>{assigneeLabel(item)}</td>
                      <td className={item.due_date || item.due_text ? undefined : "muted"}>{dueLabel(item)}</td>
                      <td>
                        <SourceLinks indexes={item.source_segments} onSelect={select} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          {minutes.open_questions.length > 0 ? (
            <section aria-labelledby="minutes-questions">
              <h3 id="minutes-questions">Открытые вопросы</h3>
              <ul>
                {minutes.open_questions.map((question, position) => (
                  <li key={position}>{question}</li>
                ))}
              </ul>
            </section>
          ) : null}
        </>
      ) : null}

      <section aria-labelledby="minutes-transcript">
        <h3 id="minutes-transcript">Расшифровка</h3>
        {transcript === null ? (
          <p className="muted">Расшифровка недоступна.</p>
        ) : (
          <ol className="transcript-list">
            {transcript.segments.map((segment) => (
              <li
                key={segment.index}
                id={`segment-${segment.index}`}
                className={highlighted === segment.index ? "is-highlighted" : undefined}
                aria-current={highlighted === segment.index ? "true" : undefined}
              >
                <span className="transcript-time">{formatTimestamp(segment.start_ms)}</span>{" "}
                <strong>{speakerName(segment.speaker, speakers)}:</strong> {segment.text}
              </li>
            ))}
          </ol>
        )}
      </section>
    </article>
  );
}
