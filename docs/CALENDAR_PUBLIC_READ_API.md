# Issue #12 — stable public CalendarEvents read API

Статус: реализовано в локальной `integration/kimi/rc4-rc5`.

## Публичная функция

```python
async def read_calendar_events(
    session: AsyncSession,
    principal: Principal,
    start: datetime,
    end: datetime,
    now: datetime | None = None,
    selected_only: bool = False,
) -> CalendarEventsResponse
```

`backend/src/copilot_api/services/calendar_read.py` не требует CalDAV client, cipher или Settings. Функция использует только SQLAlchemy session и server principal. `CalendarService.events` и RC5 `RC4CalendarFeed` делегируют к ней.

## Семантика

- `start >= end` → `CalendarIntegrationError`.
- Все queries фильтруют `organization_id` и `owner_id` из principal; client tenant payload не используется.
- Zero-length events поддерживаются по тому же правилу, что и раньше.
- `now` опционален для deterministic deadline tests; default — текущее UTC время.
- `selected_only=False` по умолчанию сохраняет историю уже импортированных events для Dashboard.
- `selected_only=True` включает только calendars, выбранные в текущий момент для sync. RC5 использует этот режим, чтобы снятые с выбора календари не вызывали новые уведомления.
- CANCELLED исключен из response.
- Response остается `CalendarEventsResponse` с `event_id`, `occurrence_id`, `source_id`, UTC times, original `time_zone`, optional AI fields, conflicts, daily load, schedule summary и deadline IDs.

RC5 продолжает читать только contract, не модифицирует RC4 tables и не получает CalDAV href/credentials. Existing `GET /api/v1/calendar/events` сохраняет прежнее поведение history по умолчанию.

## Tests

- RC4 adapter выполняет RC4 calendar fixtures через настоящие RC4 tables.
- `selected_only=True` после deselect/revoke возвращает пустой список, а history default сохраняет события.
- RC5 upcoming/reschedule/cancel/conflict/deadline/dedup/unlink и owner isolation используют публичную функцию.
- `now` позволяет deterministic deadline checks без sleep и без дополнительных AI calls.
