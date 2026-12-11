"""Mock RC4 calendar data in the `CalendarEventsResponse` shape (docs/API_CONTRACT.md §10,
docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md). Used instead of real CalDAV / Yandex Calendar."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4, uuid5

CALENDAR_ID = UUID("6c8f1a52-0a0c-4b6e-9a51-2f6d4f5a7b10")


def calendar_event(
    start_at: datetime,
    minutes: int = 60,
    *,
    summary: str = "Совет директоров",
    occurrence_id: str | None = None,
    uid: str = "event-uid@yandex.ru",
    event_id: UUID | None = None,
    source_id: UUID | None = None,
    status: str = "CONFIRMED",
    all_day: bool = False,
    score: int | None = None,
    location: str | None = "Переговорная 5",
    description: str | None = "Конфиденциальная повестка: сделка M&A",
) -> dict[str, Any]:
    occurrence = occurrence_id or f"{uid}:{start_at.strftime('%Y%m%dT%H%M%SZ')}"
    event = event_id or uuid4()
    return {
        "event_id": str(event),
        "calendar_id": str(CALENDAR_ID),
        "uid": uid,
        "occurrence_id": occurrence,
        "summary": summary,
        "description": description,
        "location": location,
        "start_at": start_at.isoformat(),
        "end_at": (start_at + timedelta(minutes=minutes)).isoformat(),
        "time_zone": "Asia/Yekaterinburg",
        "all_day": all_day,
        "status": status,
        "conflict_event_ids": [],
        "source_id": str(source_id or uuid5(CALENDAR_ID, occurrence)),
        "score": score,
        "ai_summary": "Утверждение бюджета" if score is not None else None,
        "importance_reason": "Решение по бюджету" if score is not None else None,
        "next_step": "Подготовить тезисы" if score is not None else None,
    }


def calendar_response(
    *events: dict[str, Any], deadline_event_ids: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Like RC4: CANCELLED filtered out, conflicts computed as interval overlaps."""
    active = [dict(event) for event in events if event["status"] != "CANCELLED"]
    for event in active:
        event["conflict_event_ids"] = [
            other["event_id"]
            for other in active
            if other is not event
            and not event["all_day"]
            and not other["all_day"]
            and other["start_at"] < event["end_at"]
            and event["start_at"] < other["end_at"]
        ]
    return {
        "events": active,
        "daily_load": [],
        "schedule_summary": f"Событий: {len(active)}",
        "deadline_event_ids": list(deadline_event_ids),
    }
