import { useId, useState } from "react";
import type { FormEvent } from "react";
import { assigneeLabel, dueLabel, formatTimestamp } from "./format";
import type { ItemChanges, ItemKind, ItemView, MinutesView, SourceView } from "./types";

interface MinutesEditorProps {
  minutes: MinutesView;
  canRegenerate: boolean;
  selectedSegmentId: string | null;
  citedItemId?: string;
  onSeekSource: (source: SourceView) => void;
  onSummary: (summary: string) => Promise<void>;
  onAdd: (kind: ItemKind, changes: ItemChanges) => Promise<void>;
  onEdit: (itemId: string, changes: ItemChanges) => Promise<void>;
  onReview: (itemId: string, verdict: "confirm" | "reject" | "reopen" | "complete" | "restore") => Promise<void>;
  onDelete: (itemId: string) => Promise<void>;
  onRegenerate: () => Promise<void>;
}

/** AI-generated and user-confirmed data are always labelled apart. */
export function ItemBadges({ item }: { item: ItemView }) {
  return (
    <span className="meeting-item-badges">
      {item.origin === "ai" ? <span className="meeting-tag tag-ai">ИИ</span> : <span className="meeting-tag tag-user">вручную</span>}
      {item.review_status === "confirmed" ? <span className="meeting-tag tag-confirmed">подтверждено</span> : null}
      {item.review_status === "proposed" ? <span className="meeting-tag">предложено</span> : null}
      {item.review_status === "rejected" ? <span className="meeting-tag tag-rejected">отклонено</span> : null}
      {item.edited ? <span className="meeting-tag">изменено</span> : null}
      {item.needs_review ? (
        <span className="meeting-tag tag-warning" title="Расшифровка заменена: ссылки на фрагменты сброшены">нужна проверка</span>
      ) : null}
    </span>
  );
}

function Sources({ sources, onSeek }: { sources: SourceView[]; onSeek: (source: SourceView) => void }) {
  if (sources.length === 0) return <span className="muted">без ссылки на фрагмент</span>;
  return (
    <>
      {sources.map((source) => (
        <button key={source.segment_id} type="button" className="link-button" onClick={() => onSeek(source)}>
          {formatTimestamp(source.start_ms)}
        </button>
      ))}
    </>
  );
}

function ItemForm({
  kind,
  initial,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  kind: ItemKind;
  initial?: ItemView;
  submitLabel: string;
  onSubmit: (changes: ItemChanges) => Promise<void>;
  onCancel?: () => void;
}) {
  const ids = useId();
  const [text, setText] = useState(initial?.text ?? "");
  const [assignee, setAssignee] = useState(initial?.assignee ?? "");
  const [dueDate, setDueDate] = useState(initial?.due_date ?? "");
  const [dueText, setDueText] = useState(initial?.due_text ?? "");
  const [saving, setSaving] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    setSaving(true);
    try {
      const changes: ItemChanges = { text: text.trim() };
      if (kind === "action_item") {
        changes.assignee = assignee.trim() || null;
        changes.due_date = dueDate || null;
        changes.due_text = dueText.trim() || null;
      }
      await onSubmit(changes);
      if (!initial) {
        setText("");
        setAssignee("");
        setDueDate("");
        setDueText("");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <form className="meeting-item-form" onSubmit={(event) => void submit(event)}>
      <label htmlFor={`${ids}-text`}>{kind === "decision" ? "Решение" : "Поручение"}</label>
      <input id={`${ids}-text`} value={text} maxLength={500} onChange={(event) => setText(event.target.value)} />
      {kind === "action_item" ? (
        <div className="meeting-item-fields">
          <label>
            Ответственный <input value={assignee} maxLength={120} onChange={(event) => setAssignee(event.target.value)} />
          </label>
          <label>
            Срок <input type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} />
          </label>
          <label>
            Срок словами <input value={dueText} maxLength={120} onChange={(event) => setDueText(event.target.value)} />
          </label>
        </div>
      ) : null}
      <div className="meeting-item-actions">
        <button className="button button-secondary button-small" type="submit" disabled={saving || !text.trim()}>
          {submitLabel}
        </button>
        {onCancel ? (
          <button className="button button-small" type="button" onClick={onCancel}>
            Отмена
          </button>
        ) : null}
      </div>
    </form>
  );
}

function ItemRow({ item, props }: { item: ItemView; props: MinutesEditorProps }) {
  const [editing, setEditing] = useState(false);
  if (editing) {
    return (
      <li>
        <ItemForm
          kind={item.kind}
          initial={item}
          submitLabel="Сохранить"
          onSubmit={async (changes) => {
            await props.onEdit(item.item_id, changes);
            setEditing(false);
          }}
          onCancel={() => setEditing(false)}
        />
      </li>
    );
  }
  return (
    <li id={`item-${item.item_id}`} tabIndex={-1}
        aria-current={props.citedItemId === item.item_id ? "true" : undefined}
        className={item.review_status === "rejected" ? "meeting-item is-rejected" : "meeting-item"}>
      <div>
        <strong>{item.text}</strong> <ItemBadges item={item} />
      </div>
      {item.kind === "action_item" ? (
        <div className="meeting-item-meta">
          <span className={item.assignee ? undefined : "muted"}>Ответственный: {assigneeLabel(item)}</span>
          <span className={item.due_date || item.due_text ? undefined : "muted"}>Срок: {dueLabel(item)}</span>
        </div>
      ) : null}
      <div className="meeting-item-meta">
        Источник: <Sources sources={item.sources} onSeek={props.onSeekSource} />
      </div>
      <div className="meeting-item-actions">
        {item.kind === "action_item" && item.review_status === "confirmed" &&
          <button type="button" className="button button-secondary button-small"
            onClick={() => void props.onReview(item.item_id, item.completed ? "restore" : "complete")}>
            {item.completed ? "Выполнено · вернуть в работу" : "Завершить поручение"}
          </button>}
        {item.review_status !== "confirmed" ? (
          <button className="button button-secondary button-small" type="button" onClick={() => void props.onReview(item.item_id, "confirm")}>
            Подтвердить
          </button>
        ) : null}
        {item.review_status !== "rejected" ? (
          <button className="button button-small" type="button" onClick={() => void props.onReview(item.item_id, "reject")}>
            Отклонить
          </button>
        ) : (
          <button className="button button-small" type="button" onClick={() => void props.onReview(item.item_id, "reopen")}>
            Вернуть
          </button>
        )}
        <button className="button button-small" type="button" onClick={() => setEditing(true)}>
          Изменить
        </button>
        <button className="button button-danger-outline button-small" type="button" onClick={() => void props.onDelete(item.item_id)}>
          Удалить
        </button>
      </div>
    </li>
  );
}

export function MinutesEditor(props: MinutesEditorProps) {
  const { minutes } = props;
  const [summary, setSummary] = useState(minutes.summary);
  const [editingSummary, setEditingSummary] = useState(false);
  const [busy, setBusy] = useState(false);

  async function saveSummary() {
    setBusy(true);
    try {
      await props.onSummary(summary);
      setEditingSummary(false);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="meeting-minutes" aria-labelledby="meeting-minutes-title">
      <div className="section-heading">
        <h2 id="meeting-minutes-title">Протокол</h2>
        {minutes.generated_by === "none" && <p role="status">Протокол не сформирован. Расшифровка сохранена.</p>}
        {props.canRegenerate ? (
          <button className="button button-secondary button-small" type="button" disabled={busy} onClick={() => { setBusy(true); void props.onRegenerate().finally(() => setBusy(false)); }}>
            Пересоставить (ИИ)
          </button>
        ) : null}
      </div>
      {minutes.stale ? (
        <p className="meeting-mock-note" role="status">
          Расшифровка изменилась после составления протокола — пересоставьте его или проверьте пункты.
        </p>
      ) : null}
      <p className="muted">
        Пункты с меткой «ИИ» — предложения; подтвердите или отклоните их. Ваши правки не перезаписываются при пересоставлении.
      </p>

      <div>
        <h3>
          Краткое содержание{" "}
          <span className={`meeting-tag ${minutes.summary_origin === "ai" ? "tag-ai" : "tag-user"}`}>
            {minutes.summary_origin === "ai" ? "ИИ" : "вручную"}
          </span>
        </h3>
        {editingSummary ? (
          <div className="segment-editor">
            <textarea value={summary} maxLength={2000} onChange={(event) => setSummary(event.target.value)} aria-label="Краткое содержание" />
            <button className="button button-secondary button-small" type="button" disabled={busy} onClick={() => void saveSummary()}>
              Сохранить
            </button>
            <button className="button button-small" type="button" onClick={() => { setSummary(minutes.summary); setEditingSummary(false); }}>
              Отмена
            </button>
          </div>
        ) : (
          <p>
            {minutes.summary || <span className="muted">Нет краткого содержания.</span>}{" "}
            <button type="button" className="link-button" onClick={() => setEditingSummary(true)}>
              изменить
            </button>
          </p>
        )}
      </div>

      {(["decision", "action_item"] as const).map((kind) => {
        const items = kind === "decision" ? minutes.decisions : minutes.action_items;
        return (
          <div key={kind}>
            <h3>{kind === "decision" ? "Решения" : "Поручения"}</h3>
            {items.length === 0 ? <p className="muted">{kind === "decision" ? "Решений нет." : "Поручений нет."}</p> : null}
            <ul className="meeting-items">
              {items.map((item) => (
                <ItemRow key={`${item.item_id}:${item.review_status}:${item.text}`} item={item} props={props} />
              ))}
            </ul>
            <details>
              <summary>{kind === "decision" ? "Добавить решение" : "Добавить поручение"}</summary>
              <ItemForm
                kind={kind}
                submitLabel="Добавить"
                onSubmit={(changes) =>
                  props.onAdd(kind, {
                    ...changes,
                    source_segment_ids: props.selectedSegmentId ? [props.selectedSegmentId] : [],
                  })
                }
              />
              <p className="muted">
                {props.selectedSegmentId ? "Источником станет выбранный фрагмент расшифровки." : "Выберите фрагмент в расшифровке, чтобы сослаться на него."}
              </p>
            </details>
          </div>
        );
      })}

      {minutes.open_questions.length > 0 ? (
        <div>
          <h3>Открытые вопросы</h3>
          <ul>
            {minutes.open_questions.map((question, position) => (
              <li key={position}>{question}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
