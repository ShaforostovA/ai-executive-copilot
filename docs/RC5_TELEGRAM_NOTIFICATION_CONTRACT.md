# RC5 Telegram notifications — calendar handoff для Claude Code

Это **technical plan и фактический RC4 contract**, не реализация Telegram. Telegram transport, account linking, outbox, worker, bot commands, digests и notification settings принадлежат Claude Code. Ветки/MR Claude не изменяются и не объединяются Kimi.

## 1. Доступные RC4 данные

Для календарного события после sync доступны:

| Поле | Назначение |
|---|---|
| `tenant_id`/`owner_id` из server principal | Обязательная маршрутизация tenant/owner |
| `source_id` | Stable SourceMessage UUID и internal source link |
| `source_type=yandex_calendar` | Общий Dashboard/notification source filter |
| `uid` + `occurrence_id` | Stable event/occurrence identity, включая recurring |
| `summary`/`description`/`location` | Notification content после проверки privacy |
| `start_at`/`end_at` | UTC timestamps |
| `time_zone`/`all_day` | Корректное пользовательское представление |
| `score` | Общая priority 0–100 при наличии AnalysisResult |
| `summary`/`importance_reason`/`next_step` | AI summary и recommended action |
| `conflict_event_ids` | Deterministic schedule conflicts |
| `deadline_event_ids` | Events с approaching deterministic deadline flag |
| `schedule_summary`/`daily_load` | Digest aggregates без дополнительного AI |

Sources: `GET /api/v1/calendar/events?start=<ISO>&end=<ISO>`, общий `GET /api/v1/dashboard`, `GET /api/v1/sources/{source_id}`. Все требуют текущую session и не принимают tenant/owner из client payload.

Не передавать в Telegram CalDAV href, app password, ciphertext, access tokens, session cookies или production env.

## 2. Рекомендуемая интеграция outbox

Claude может использовать существующие `SourceMessage`/`AnalysisResult` как read model и собственные RC5 tables для outbox. Не менять RC4 `20261210_0003_rc4_calendar.py`; новый RC5 migration должен иметь уникальный revision и down_revision по фактическому главному chain.

Рекомендуемый idempotency key:

```text
telegram:<organization_id>:<owner_id>:<source_id>:<analysis_item_id>:<notification_kind>
```

Для recurring event дополнительно учитывать `occurrence_id`; для changed event — новый `analysis_item_id`. Не посылать повторно unchanged event. Notification worker не вызывает GigaChat для повторного анализа и не меняет calendar sync tokens.

Предлагаемые notification kinds:

- `important_meeting` — score выше согласованного user threshold;
- `upcoming_meeting` — по user lead time, используя start_at/time_zone;
- `schedule_conflict` — один notification на пару, детерминированный canonical ordering event IDs;
- `deadline_approaching` — по `deadline_event_ids` и user settings;
- `schedule_digest` — schedule_summary/daily_load, без нового AI call.

## 3. Scheduler и concurrency

Не использовать CalendarSyncScheduler как notification worker. RC5 worker имеет собственный bounded lifecycle и outbox locking; dependencies фиксируются в Issue #6/RC5 Issues. Calendar manual/auto sync сохраняет per-owner advisory lock, notification outbox должен использовать собственный lock/claim без взаимного deadlock.

Production automatic calendar sync остается `COPILOT_CALENDAR_AUTO_SYNC_ENABLED=false`. RC5 notification transport не должен включать его неявно.

## 4. Live boundary и acceptance

RC4 calendar протестирован только mock providers. Telegram worker должен использовать mock calendar payloads и mock Telegram transport до отдельных live разрешений. Для calendar live protocol использовать `docs/CALENDAR_LIVE_ACCEPTANCE.md`.

Совместный RC4→RC5 acceptance позже должен подтвердить: calendar sync → analysis → outbox → exactly-once notification semantics по ключу → retry без дублей → revoke/unlink прекращает уведомления. Не выдавать mock notification за реальный Telegram delivery.
