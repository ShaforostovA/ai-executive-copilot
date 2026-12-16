# RC5 Notification worker и outbox

Дата: 10.12.2026. Статус: **mock-tested** (PostgreSQL integration + mock Telegram transport). Live Telegram не проверялся.

Архитектура — [ADR](architecture/TELEGRAM_INTEGRATION.md), API — [TELEGRAM_API_CONTRACT.md](TELEGRAM_API_CONTRACT.md).

## 1. Цикл worker

`python -m copilot_api.telegram worker` (или `all` вместе с ботом). Каждые `COPILOT_TELEGRAM_WORKER_INTERVAL_SECONDS` (5 с):

1. **Expire pending links** — просроченные `PENDING` → `EXPIRED`.
2. **Producers** для каждого владельца с `ACTIVE` привязкой:
   - `AnalysisNotificationSource` — новые `analysis_results` после водяного знака `(created_at, id)`, но не раньше `linked_at`; повторный просмотр последних 2 минут ловит поздно закоммиченные анализы, дубли отсекает `dedup_key = analysis:<id>`. Для писем `score ≥ 80` → `URGENT_EMAIL`, иначе `IMPORTANT_EVENT`; анализ события календаря (`source_type = yandex_calendar`) → `IMPORTANT_MEETING` (только будущие события, ключ `important_meeting:<source_id>:<analysis_id>`); настройки категорий и `min_score` проверяются уже при постановке.
   - `IntegrationErrorSource` — `connections.status IN (ERROR, DEGRADED)` → `integration:<connection>:<status>:<локальная дата>`.
   - `DigestScheduler` — утренний дайджест/вечерняя сводка в окне `[время, время + 3 ч)` локального часового пояса, ключ `digest:<kind>:<дата>`.
   - `CalendarNotificationSource` — окно `now … now + 72 ч` из `CalendarFeed` (RC4 `CalendarService.events` или fixtures): `MEETING` за `meeting_lead_minutes`, `SCHEDULE_CONFLICT` по паре, `DEADLINE` по `deadline_event_ids`. Ключи содержат occurrence и версию (start/end) — см. `docs/RC5_HANDOFF.md` §2.1.
   - `reconcile_calendar_queue` — queued календарные строки, чье событие перенесено, отменено или уже началось, → `CANCELLED source_changed` / `SKIPPED expired` (условный `UPDATE … WHERE status IN (PENDING, DEFERRED, RETRY)`, захваченные dispatcher'ом строки не трогаются).
   - `update_outdated_calendar_messages` — уже доставленные `MEETING`/`DEADLINE` о будущих событиях, которые перенесены или отменены, редактируются через `editMessageText` один раз (`payload.outdated`). При недоступном календаре ничего не редактируется.
3. **Dispatcher** — захват до `DISPATCH_BATCH_SIZE` (50) строк, параллельно не более `MAX_CONCURRENCY` (4).

Producers не вызывают GigaChat и не меняют таблицы почты/календаря; Telegram вызывается только для правки уже доставленных календарных напоминаний. `CalendarSyncScheduler` RC4 не используется.

## 2. Статусы и переходы

```
PENDING ──claim──> SENDING ──ok──> SENT
   ^                  │
   │                  ├─ mute / тишина ──> DEFERRED (next_attempt_at = конец окна) ──> снова в очередь
   │                  ├─ 429 ──> RETRY (через retry_after, попытка не считается)
   │                  ├─ сеть до отправки / 5xx ──> RETRY (backoff) │ FAILED после MAX_ATTEMPTS
   │                  ├─ сеть после отправки (ambiguous) ──> RETRY через 300 с │ FAILED
   │                  ├─ 400/409 ──> FAILED bad_request
   │                  ├─ 403 (бот заблокирован) ──> FAILED forbidden + unlink + отмена очереди
   │                  ├─ категория выключена / оценка ниже min_score ──> SKIPPED
   │                  ├─ событие календаря изменено/отменено ──> CANCELLED source_changed
   │                  ├─ событие уже началось ──> SKIPPED expired
   │                  └─ нет активной привязки ──> CANCELLED not_linked
   └── unlink / смена владельца Telegram ──> CANCELLED
```

Захват: `SELECT … FOR UPDATE SKIP LOCKED` по `status IN (PENDING, RETRY, DEFERRED) AND next_attempt_at <= now()` и `SENDING` с истекшим `lease_until` (60 с). Итог записывается только если строка все еще `SENDING`.

## 3. Retry и backoff

`delay = min(RETRY_MAX, RETRY_BASE · 2^(attempts−1)) · (0,9…1,1)`; по умолчанию 30 с, 60 с, 120 с … до 30 минут, `MAX_ATTEMPTS = 5`. Неоднозначный сбой повторяется не раньше чем через `AMBIGUOUS_RETRY_SECONDS` (300 с), чтобы снизить вероятность дубля. 429 ставит паузу всему dispatcher процесса на `retry_after`.

## 4. Rate limits

Официальный FAQ: ~1 сообщение/с в чате, ~30 сообщений/с всего. Worker: 25 сообщений/с и интервал 1,1 с на chat в пределах процесса. Между процессами лимит не координируется — при превышении сработает 429 и пауза; на одном VPS рекомендуется один экземпляр worker.

## 5. Повторные доставки (at-least-once)

Telegram Bot API не принимает ключ идемпотентности для `sendMessage`, поэтому exactly-once **не гарантируется**. Дубль возможен, если:

1. запрос дошел до Telegram, но ответ потерян (read timeout, разрыв соединения) — `ambiguous`;
2. процесс упал после ответа Telegram, но до записи `SENT` (строка вернется после истечения lease);
3. отправка длилась дольше lease (60 с при timeout 10 с практически исключено).

Минимизация: dedup постановки по `dedup_key`, запись `SENT` сразу после ответа, длинная пауза перед повтором ambiguous-сбоя, ограничение попыток. Обнаружить дубль задним числом нельзя: Bot API не дает читать историю отправленных сообщений.

## 6. Перезапуск и несколько экземпляров

- Очередь, водяные знаки и даты дайджестов хранятся в PostgreSQL; in-memory только rate limiter.
- После рестарта зависшие `SENDING` возвращаются после lease; `PENDING/RETRY/DEFERRED` продолжаются по `next_attempt_at`.
- Несколько worker безопасны: `SKIP LOCKED` для отправки, `ON CONFLICT DO NOTHING` для постановки, монотонное обновление водяного знака. Проверено тестом с тремя параллельными worker (9 уведомлений → 9 сообщений).

## 7. Приватность и логи

- В outbox хранятся только ссылки (`analysis_id`, `connection_id`, дата дайджеста) и служебные поля; текст формируется при отправке по текущему `content_mode`.
- Полный текст писем не отправляется; в `MINIMAL` нет темы, резюме и причин.
- Логи: только метод Bot API, код ошибки и тип исключения. URL с bot token в логах `httpx`/`httpcore` редактируется фильтром (`bot<redacted>`), что проверено тестом.

## 8. Настройки окружения

| Переменная | По умолчанию |
|---|---|
| `COPILOT_TELEGRAM_TRANSPORT` | `disabled` (`mock` — local demo/tests, `live` — реальный бот) |
| `COPILOT_TELEGRAM_BOT_TOKEN` | — (обязательно для `live`, только сервер) |
| `COPILOT_TELEGRAM_BOT_USERNAME` | — (для deep link) |
| `COPILOT_TELEGRAM_WEB_APP_URL` | `http://127.0.0.1:5173` |
| `COPILOT_TELEGRAM_WORKER_INTERVAL_SECONDS` | 5 |
| `COPILOT_TELEGRAM_DISPATCH_BATCH_SIZE` / `MAX_CONCURRENCY` | 50 / 4 |
| `COPILOT_TELEGRAM_MAX_ATTEMPTS` | 5 |
| `COPILOT_TELEGRAM_RETRY_BASE_SECONDS` / `RETRY_MAX_SECONDS` | 30 / 1800 |
| `COPILOT_TELEGRAM_AMBIGUOUS_RETRY_SECONDS` | 300 |
| `COPILOT_TELEGRAM_LEASE_SECONDS` | 60 |
| `COPILOT_TELEGRAM_GLOBAL_MESSAGES_PER_SECOND` / `PER_CHAT_INTERVAL_SECONDS` | 25 / 1.1 |

`mock` запрещен при `COPILOT_ENVIRONMENT=production`.
