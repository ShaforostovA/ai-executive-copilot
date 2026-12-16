"""Telegram message texts. Rendered at send time from stored data and current settings.

Privacy rules: email bodies are never included; MINIMAL mode contains no subject, summary or
reasons. All dynamic values are HTML-escaped (Bot API parse_mode=HTML).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape
from uuid import UUID

from copilot_api.notifications.calendar_feed import CalendarOccurrence, CalendarSnapshot
from copilot_api.notifications.categories import (
    ContentMode,
    NotificationCategory,
    local_now,
)
from copilot_api.notifications.sources import EventItem, IntegrationProblem
from copilot_api.telegram.transport import MAX_MESSAGE_LENGTH

PROVIDER_LABELS = {
    "yandex_email": "Яндекс Почта",
    "yandex_calendar": "Яндекс Календарь",
    "email": "Почта",
    "synthetic": "Синтетический источник",
}
BAND_LABELS = (
    ("critical", "Срочно"),
    ("high", "Высокий"),
    ("medium", "Средний"),
    ("low", "Низкий"),
)


def h(value: object) -> str:
    return escape(str(value), quote=False)


def link(url: str, label: str) -> str:
    return f'<a href="{escape(url, quote=True)}">{h(label)}</a>'


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider, provider)


def clip(text: str, limit: int = MAX_MESSAGE_LENGTH) -> str:
    if len(text) <= limit:
        return text
    suffix = "\n…"
    # Cut on a line boundary so HTML tags opened on one line are not split.
    cut = text.rfind("\n", 0, limit - len(suffix))
    return text[: cut if cut > 0 else limit - len(suffix)] + suffix


def short(text: str, limit: int = 300) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def format_local_time(value: datetime, timezone: str) -> str:
    return local_now(timezone, value).strftime("%d.%m %H:%M")


@dataclass(frozen=True)
class RenderContext:
    content_mode: ContentMode
    timezone: str
    web_url: str  # base URL of the web application, without trailing slash

    def url(self, path: str) -> str:
        return self.web_url.rstrip("/") + path


def event_block(item: EventItem, context: RenderContext, *, numbered: int | None = None) -> str:
    prefix = f"{numbered}. " if numbered is not None else ""
    header = (
        f"{prefix}<b>{item.score}/100</b> · {h(provider_label(item.source_type))} · "
        f"{h(format_local_time(item.source_timestamp, context.timezone))}"
    )
    lines = [header]
    if context.content_mode is ContentMode.EXTENDED:
        lines.append(f"Тема: {h(short(item.title, 200))}")
    if context.content_mode in (ContentMode.STANDARD, ContentMode.EXTENDED):
        lines.append(h(short(item.summary)))
        if context.content_mode is ContentMode.EXTENDED:
            lines.append(f"Почему важно: {h(short(item.importance_reason))}")
        lines.append(f"Что сделать: {h(short(item.next_step, 200))}")
    lines.append(link(context.url(f"/sources/{item.source_id}"), "Открыть в веб-приложении"))
    return "\n".join(lines)


def render_event(category: NotificationCategory, item: EventItem, context: RenderContext) -> str:
    title = (
        "🔴 <b>Срочное письмо</b>"
        if category is NotificationCategory.URGENT_EMAIL
        else "🟠 <b>Важное событие</b>"
    )
    return clip(f"{title}\n{event_block(item, context)}")


def render_email_deadline(item: EventItem, offset_minutes: int, context: RenderContext) -> str:
    assert item.deadline_at is not None
    lines = [
        "⏰ <b>Срок из письма</b>",
        f"Напоминание за {offset_minutes // 60} ч · "
        f"{h(format_local_time(item.deadline_at, context.timezone))}",
    ]
    if context.content_mode is not ContentMode.MINIMAL and item.deadline_text:
        lines.append(f"Указано в письме: {h(short(item.deadline_text, 200))}")
    if context.content_mode is ContentMode.EXTENDED:
        lines.append(f"Тема: {h(short(item.title, 200))}")
    lines.append(link(context.url(f"/sources/{item.source_id}"), "Открыть письмо"))
    return clip("\n".join(lines))


def render_integration_problem(
    problem: IntegrationProblem | None, status: str, provider: str, context: RenderContext
) -> str:
    lines = [
        "⚠️ <b>Проблема интеграции</b>",
        f"{h(provider_label(provider))}: {'ошибка' if status == 'ERROR' else 'работает с задержками'}.",
    ]
    if problem is not None and context.content_mode is not ContentMode.MINIMAL:
        lines.append(h(short(problem.detail, 200)))
    lines.append(link(context.url("/integrations"), "Проверить подключение"))
    return clip("\n".join(lines))


def render_test(context: RenderContext) -> str:
    return clip(
        "✅ <b>Тестовое уведомление AI Executive Co-pilot</b>\n"
        "Доставка в Telegram работает.\n"
        f"Режим содержимого: {h(content_mode_label(context.content_mode))}.\n"
        + link(context.url("/notifications"), "Настройки уведомлений")
    )


def render_meeting_ready(recording_id: UUID, title: str, context: RenderContext) -> str:
    lines = ["✅ <b>Протокол встречи готов</b>"]
    if context.content_mode is not ContentMode.MINIMAL and title:
        lines.append(h(short(title, 200)))
    lines.append(link(context.url(f"/meetings/{recording_id}"), "Открыть встречу и протокол"))
    return clip("\n".join(lines))


def content_mode_label(mode: ContentMode) -> str:
    return {
        ContentMode.MINIMAL: "минимальный (без содержания писем)",
        ContentMode.STANDARD: "стандартный (AI-резюме и действие)",
        ContentMode.EXTENDED: "расширенный (с темой письма)",
    }[mode]


@dataclass(frozen=True)
class DigestData:
    kind: str  # "morning" | "evening"
    period_label: str
    counts: dict[str, int]
    top: Sequence[EventItem]
    problems: Sequence[IntegrationProblem]
    calendar: CalendarSnapshot
    meetings_until: datetime | None = None
    email_deadlines: Sequence[EventItem] = ()


def render_counts(counts: dict[str, int]) -> str:
    total = sum(counts.values())
    if total == 0:
        return "Новых проанализированных событий нет."
    parts = [f"{label}: {counts.get(key, 0)}" for key, label in BAND_LABELS if counts.get(key)]
    return f"Новых событий: {total} ({', '.join(parts)})."


def meeting_time(item: CalendarOccurrence, context: RenderContext) -> str:
    start = local_now(context.timezone, item.start_at)
    if item.all_day:
        return f"{start:%d.%m}, весь день"
    end = local_now(context.timezone, item.end_at)
    return f"{start:%d.%m %H:%M}–{end:%H:%M}"


def meeting_title(item: CalendarOccurrence, context: RenderContext) -> str:
    """MINIMAL hides meeting titles; descriptions are never sent."""
    if context.content_mode is ContentMode.MINIMAL:
        return "встреча"
    return h(short(item.summary, 120)) or "встреча"


def _email_deadline_lines(items: Sequence[EventItem], context: RenderContext) -> list[str]:
    lines: list[str] = []
    for item in items[:5]:
        if item.deadline_at is None:
            continue
        title = (
            "письмо" if context.content_mode is ContentMode.MINIMAL else h(short(item.title, 120))
        )
        lines.append(
            f"• {format_local_time(item.deadline_at, context.timezone)} — {title} (из письма)"
        )
    if len(items) > 5:
        lines.append(f"…и еще {len(items) - 5} сроков из писем")
    return lines


def render_agenda(
    calendar: CalendarSnapshot,
    context: RenderContext,
    meetings_until: datetime | None = None,
    email_deadlines: Sequence[EventItem] = (),
) -> list[str]:
    if not calendar.available:
        email_lines = _email_deadline_lines(email_deadlines, context)
        return [
            f"Встречи: {h(calendar.reason or 'календарь недоступен')}",
            *(
                ["<b>Сроки из писем</b>", *email_lines]
                if email_lines
                else [f"Дедлайны: {h(calendar.reason or 'календарь недоступен')}"]
            ),
        ]
    meetings = [
        item
        for item in calendar.active()
        if meetings_until is None or item.start_at < meetings_until
    ]
    shown = {item.event_id for item in meetings}
    lines: list[str] = []
    if meetings:
        lines.append("<b>Встречи</b>")
        for item in meetings[:8]:
            lines.append(f"• {meeting_time(item, context)} — {meeting_title(item, context)}")
        if len(meetings) > 8:
            lines.append(f"…и еще {len(meetings) - 8}")
    else:
        lines.append("Встречи: в этот период встреч нет.")
    conflicts = [
        pair
        for pair in calendar.conflict_pairs()
        if pair[0].event_id in shown or pair[1].event_id in shown
    ]
    if conflicts:
        lines.append(f"⚠️ Конфликтов расписания: {len(conflicts)}")
    deadlines = calendar.deadlines()
    if deadlines:
        lines.append("<b>Ближайшие дедлайны</b>")
        for item in deadlines[:5]:
            lines.append(f"• {meeting_time(item, context)} — {meeting_title(item, context)}")
    email_lines = _email_deadline_lines(email_deadlines, context)
    if email_lines:
        lines.append("<b>Сроки из писем</b>")
        lines.extend(email_lines)
    elif not deadlines:
        lines.append("Ближайших дедлайнов в календаре нет.")
    return lines


def _ai_lines(item: CalendarOccurrence, context: RenderContext) -> list[str]:
    lines: list[str] = []
    if context.content_mode is ContentMode.MINIMAL:
        return lines
    if item.ai_summary:
        lines.append(h(short(item.ai_summary)))
    if context.content_mode is ContentMode.EXTENDED and item.location:
        lines.append(f"Место: {h(short(item.location, 120))}")
    if item.next_step:
        lines.append(f"Что сделать: {h(short(item.next_step, 200))}")
    return lines


def _calendar_link(item: CalendarOccurrence, context: RenderContext) -> str:
    path = f"/sources/{item.source_id}" if item.source_id else "/calendar"
    return link(context.url(path), "Открыть в веб-приложении")


def render_upcoming_meeting(
    item: CalendarOccurrence, context: RenderContext, now: datetime, rescheduled: bool = False
) -> str:
    minutes = max(1, round((item.start_at - now).total_seconds() / 60))
    note = " (время изменено)" if rescheduled else ""
    lines = [
        f"📅 <b>Встреча через {minutes} мин</b>{note}",
        f"{meeting_time(item, context)} · {meeting_title(item, context)}",
        *_ai_lines(item, context),
        _calendar_link(item, context),
    ]
    return clip("\n".join(lines))


def render_deadline(
    item: CalendarOccurrence, context: RenderContext, rescheduled: bool = False
) -> str:
    note = " (срок изменен)" if rescheduled else ""
    lines = [
        f"⏰ <b>Приближается дедлайн</b>{note}",
        f"{meeting_time(item, context)} · {meeting_title(item, context)}",
        *_ai_lines(item, context),
        _calendar_link(item, context),
    ]
    return clip("\n".join(lines))


def render_conflict(
    first: CalendarOccurrence, second: CalendarOccurrence, context: RenderContext
) -> str:
    lines = [
        "⚠️ <b>Конфликт расписания</b>",
        f"• {meeting_time(first, context)} — {meeting_title(first, context)}",
        f"• {meeting_time(second, context)} — {meeting_title(second, context)}",
        link(context.url("/calendar"), "Открыть календарь"),
    ]
    return clip("\n".join(lines))


def render_outdated_calendar_notice(cancelled: bool, context: RenderContext) -> str:
    """Replaces an already delivered reminder whose event changed (via editMessageText)."""
    if cancelled:
        lines = [
            "❌ <b>Событие отменено или удалено из календаря</b>",
            "Напоминание больше не актуально.",
        ]
    else:
        lines = [
            "↪️ <b>Время события изменилось</b>",
            "Это напоминание устарело, актуальное придет отдельно.",
        ]
    lines.append(link(context.url("/calendar"), "Открыть календарь"))
    return "\n".join(lines)


def render_important_meeting(item: EventItem, context: RenderContext) -> str:
    lines = [
        "🗓 <b>Важная встреча</b>",
        f"<b>{item.score}/100</b> · {h(format_local_time(item.source_timestamp, context.timezone))}",
    ]
    if context.content_mode is not ContentMode.MINIMAL:
        lines.append(f"Встреча: {h(short(item.title, 200))}")
        lines.append(h(short(item.summary)))
        if context.content_mode is ContentMode.EXTENDED:
            lines.append(f"Почему важно: {h(short(item.importance_reason))}")
        lines.append(f"Что сделать: {h(short(item.next_step, 200))}")
    lines.append(link(context.url(f"/sources/{item.source_id}"), "Открыть в веб-приложении"))
    return clip("\n".join(lines))


def render_digest(data: DigestData, context: RenderContext, title: str | None = None) -> str:
    if title is None:
        title = (
            "☀️ <b>Утренний дайджест</b>" if data.kind == "morning" else "🌙 <b>Вечерняя сводка</b>"
        )
    lines = [f"{title} · {h(data.period_label)}", render_counts(data.counts)]
    urgent = [item for item in data.top if item.score >= 80]
    if urgent:
        lines.append(f"Срочных писем: {len(urgent)}.")
    if data.top:
        lines.append("")
        lines.append("<b>Главное и рекомендуемые действия</b>")
        for index, item in enumerate(data.top, start=1):
            lines.append(event_block(item, context, numbered=index))
    if data.problems:
        lines.append("")
        names = ", ".join(sorted({provider_label(problem.provider) for problem in data.problems}))
        lines.append(f"⚠️ Требуют внимания интеграции: {h(names)}")
    lines.append("")
    lines.extend(render_agenda(data.calendar, context, data.meetings_until, data.email_deadlines))
    lines.append("")
    lines.append(link(context.url("/"), "Открыть AI Executive Co-pilot"))
    return clip("\n".join(lines))
