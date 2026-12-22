import { useState } from "react";
import { formatTimestamp, speakerName } from "./format";
import type { SegmentView, SpeakerView, TranscriptView } from "./types";

interface TranscriptPanelProps {
  transcript: TranscriptView;
  highlighted: string | null;
  audioAvailable: boolean;
  onSeek: (segment: SegmentView) => void;
  onEditSegment: (segmentId: string, text: string) => Promise<void>;
  onRenameSpeakers: (names: Record<string, string | null>) => Promise<void>;
}

function SpeakerEditor({ speakers, onSave }: { speakers: SpeakerView[]; onSave: TranscriptPanelProps["onRenameSpeakers"] }) {
  const [names, setNames] = useState<Record<string, string>>(
    Object.fromEntries(speakers.map((s) => [s.label, s.display_name ?? ""])),
  );
  const [saving, setSaving] = useState(false);
  if (speakers.length === 0) return null;
  async function save() {
    setSaving(true);
    try {
      await onSave(Object.fromEntries(Object.entries(names).map(([label, name]) => [label, name.trim() || null])));
    } finally {
      setSaving(false);
    }
  }
  return (
    <details className="meeting-speakers">
      <summary>Имена участников</summary>
      <p className="muted">Метки S1, S2… определены автоматически; имена задаете вы.</p>
      {speakers.map((speaker) => (
        <label key={speaker.label} className="meeting-speaker-row">
          <span>Спикер {speaker.label.replace(/^S/, "")}</span>
          <input
            value={names[speaker.label] ?? ""}
            maxLength={120}
            placeholder="Имя не задано"
            onChange={(event) => setNames({ ...names, [speaker.label]: event.target.value })}
          />
        </label>
      ))}
      <button className="button button-secondary button-small" type="button" disabled={saving} onClick={() => void save()}>
        Сохранить имена
      </button>
    </details>
  );
}

function SegmentRow({
  segment,
  speakers,
  highlighted,
  audioAvailable,
  onSeek,
  onEdit,
}: {
  segment: SegmentView;
  speakers: SpeakerView[];
  highlighted: boolean;
  audioAvailable: boolean;
  onSeek: () => void;
  onEdit: (text: string) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(segment.text);
  const [saving, setSaving] = useState(false);

  async function save() {
    if (!draft.trim()) return;
    setSaving(true);
    try {
      await onEdit(draft.trim());
      setEditing(false);
    } finally {
      setSaving(false);
    }
  }

  return (
    <li id={`segment-${segment.segment_id}`} tabIndex={-1} className={highlighted ? "is-highlighted" : undefined} aria-current={highlighted ? "true" : undefined}>
      <button
        type="button"
        className="link-button transcript-time"
        onClick={onSeek}
        title={audioAvailable ? "Прослушать с этого места" : "Показать фрагмент"}
      >
        {formatTimestamp(segment.start_ms)}
      </button>{" "}
      <strong>{speakerName(segment.speaker, speakers)}:</strong>{" "}
      {editing ? (
        <span className="segment-editor">
          <textarea value={draft} maxLength={4000} onChange={(event) => setDraft(event.target.value)} aria-label="Текст фрагмента" />
          <button className="button button-secondary button-small" type="button" disabled={saving} onClick={() => void save()}>
            Сохранить
          </button>
          <button className="button button-small" type="button" onClick={() => { setDraft(segment.text); setEditing(false); }}>
            Отмена
          </button>
        </span>
      ) : (
        <>
          {segment.text}
          {segment.edited ? <span className="meeting-tag" title={segment.original_text ? `Распознано: ${segment.original_text}` : undefined}>изменено</span> : null}{" "}
          <button type="button" className="link-button" onClick={() => setEditing(true)} aria-label="Исправить фрагмент">
            исправить
          </button>
        </>
      )}
    </li>
  );
}

export function TranscriptPanel({ transcript, highlighted, audioAvailable, onSeek, onEditSegment, onRenameSpeakers }: TranscriptPanelProps) {
  return (
    <section aria-labelledby="meeting-transcript-title" className="meeting-transcript">
      <div className="section-heading">
        <h2 id="meeting-transcript-title">Расшифровка</h2>
        {transcript.mock_transcript ? (
          <span className="badge badge-demo" title="Синтетический текст, не распознанная речь">MOCK STT</span>
        ) : (
          <span className="badge badge-live">{transcript.model ?? transcript.provider}</span>
        )}
      </div>
      <SpeakerEditor key={transcript.speakers.map((s) => `${s.label}:${s.display_name}`).join("|")} speakers={transcript.speakers} onSave={onRenameSpeakers} />
      {transcript.segments.length === 0 ? (
        <p className="muted">Речь не найдена.</p>
      ) : (
        <ol className="transcript-list">
          {transcript.segments.map((segment) => (
            <SegmentRow
              key={`${segment.segment_id}:${segment.text}`}
              segment={segment}
              speakers={transcript.speakers}
              highlighted={highlighted === segment.segment_id}
              audioAvailable={audioAvailable}
              onSeek={() => onSeek(segment)}
              onEdit={(text) => onEditSegment(segment.segment_id, text)}
            />
          ))}
        </ol>
      )}
    </section>
  );
}
