"""Telegram message texts. Rendered at send time from stored data and current settings.

Privacy rules: email bodies are never included; MINIMAL mode contains no subject, summary or
reasons. All dynamic values are HTML-escaped (Bot API parse_mode=HTML).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape

from copilot_api.notifications.categories import (
    ContentMode,
    NotificationCategory,
    local_now,
)
from copilot_api.notifications.sources import Agenda, EventItem, IntegrationProblem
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
DEADLINES_UNAVAILABLE = "Дедлайны: источники пока не передают сроки — раздел появится позже."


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
    agenda: Agenda


def render_counts(counts: dict[str, int]) -> str:
    total = sum(counts.values())
    if total == 0:
        return "Новых проанализированных событий нет."
    parts = [f"{label}: {counts.get(key, 0)}" for key, label in BAND_LABELS if counts.get(key)]
    return f"Новых событий: {total} ({', '.join(parts)})."


def render_agenda(agenda: Agenda, context: RenderContext) -> list[str]:
    if not agenda.available:
        return [f"Встречи: {h(agenda.reason or 'календарь недоступен')}"]
    if not agenda.meetings:
        return ["Встречи: на сегодня встреч нет."]
    lines = ["<b>Встречи</b>"]
    for meeting in agenda.meetings[:8]:
        start = local_now(context.timezone, meeting.start_at).strftime("%H:%M")
        title = (
            h(short(meeting.title, 120))
            if context.content_mode is not ContentMode.MINIMAL
            else "встреча"
        )
        lines.append(f"• {start} — {title}")
    if agenda.conflicts:
        lines.append(f"⚠️ Конфликтов расписания: {len(agenda.conflicts)}")
    return lines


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
    lines.extend(render_agenda(data.agenda, context))
    lines.append(DEADLINES_UNAVAILABLE)
    lines.append("")
    lines.append(link(context.url("/"), "Открыть AI Executive Co-pilot"))
    return clip("\n".join(lines))
