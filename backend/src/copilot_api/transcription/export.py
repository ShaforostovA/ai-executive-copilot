"""Markdown / plain-text export of a meeting (RC8.2). Built from PostgreSQL only; AI-proposed
items are marked as such, rejected ones are left out, mock transcripts are labelled."""

from collections.abc import Sequence

from copilot_api.transcription.models import (
    MeetingRecording,
    MeetingSpeaker,
    MinutesItem,
    TranscriptSegmentRow,
)
from copilot_api.transcription.repository import MinutesBundle
from copilot_api.transcription.timezones import to_zone


def timecode(ms: int) -> str:
    seconds = ms // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _status(item: MinutesItem) -> str:
    if item.completed:
        return "выполнено"
    if item.review_status == "confirmed":
        return "подтверждено"
    return "предложено ИИ" if item.origin == "ai" else "добавлено вручную"


def _meeting_when(recording: MeetingRecording) -> str | None:
    if recording.meeting_at is None:
        return None
    zone = to_zone(recording.meeting_timezone) if recording.meeting_timezone else None
    moment = recording.meeting_at.astimezone(zone) if zone else recording.meeting_at
    suffix = f" ({recording.meeting_timezone})" if recording.meeting_timezone else " (UTC)"
    return moment.strftime("%d.%m.%Y %H:%M") + suffix


def render(
    recording: MeetingRecording,
    bundle: MinutesBundle,
    segments: Sequence[TranscriptSegmentRow],
    speakers: Sequence[MeetingSpeaker],
    *,
    markdown: bool,
) -> str:
    names = {s.label: s.display_name or f"Спикер {s.label[1:]}" for s in speakers}
    index_by_id = {s.id: s for s in segments}
    h1, h2 = ("# ", "## ") if markdown else ("", "")
    bullet = "- " if markdown else "• "
    lines = [f"{h1}{recording.title}", ""]
    when = _meeting_when(recording)
    if when:
        lines.append(f"Дата встречи: {when}")
    if recording.transcript_provider == "mock":
        lines.append("Внимание: расшифровка синтетическая (mock), не распознанная речь.")
    lines.append("")

    minutes = bundle.minutes
    items = [i for i in bundle.items if i.review_status != "rejected"]
    if minutes is not None:
        lines += [f"{h2}Краткое содержание", "", minutes.summary or "—", ""]
        for kind, title in (("decision", "Решения"), ("action_item", "Поручения")):
            selected = [i for i in items if i.kind == kind]
            lines += [f"{h2}{title}", ""]
            if not selected:
                lines.append("—")
            for item in selected:
                details = []
                if item.assignee:
                    details.append(f"ответственный: {item.assignee}")
                if item.due_date:
                    details.append(f"срок: {item.due_date:%d.%m.%Y}")
                elif item.due_text:
                    details.append(f"срок: «{item.due_text}»")
                cited = [
                    index_by_id[s] for s in bundle.sources.get(item.id, []) if s in index_by_id
                ]
                if cited:
                    details.append("источник: " + ", ".join(timecode(s.start_ms) for s in cited))
                details.append(_status(item))
                lines.append(f"{bullet}{item.text} ({'; '.join(details)})")
            lines.append("")
        if minutes.open_questions:
            lines += [f"{h2}Открытые вопросы", ""]
            lines += [f"{bullet}{q}" for q in minutes.open_questions]
            lines.append("")

    lines += [f"{h2}Расшифровка", ""]
    for segment in segments:
        speaker = names.get(segment.speaker_label or "", "")
        prefix = f"[{timecode(segment.start_ms)}]"
        who = f" {speaker}:" if speaker else ""
        lines.append(f"{prefix}{who} {segment.text}")
        if markdown:
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
