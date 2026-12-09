# ADR: Yandex automatic synchronization

Дата: 09.12.2026. Статус: accepted for mock-tested implementation. Production automatic sync remains disabled until live acceptance.

## Контекст

Ручная Yandex sync уже обеспечивает encrypted credentials, independent verification, per-owner advisory lock, UID cursor, idempotent analysis и AI budget. Требуется автоматическое получение новых писем без тяжелой инфраструктуры на VPS 2 vCPU/3.8 GiB.

## Решение

Использовать один bounded `YandexSyncScheduler` на FastAPI instance в application lifespan. Не добавлять Redis, Celery или отдельные services.

- `COPILOT_YANDEX_AUTO_SYNC_ENABLED=false` по умолчанию и явно в production Compose.
- Scheduler активен только при `auto_sync_enabled=true`, `gigachat_enabled=true` и PostgreSQL repository mode.
- Интервал по умолчанию 300 секунд, batch до 50, максимум 2 concurrent sync; limits ограничены настройками.
- Каждый tick получает из PostgreSQL только connections с provider account и ciphertext.
- Каждый worker создает отдельные DB session, IMAP client и GigaChatProvider context.

## Concurrency и consistency

- Локальный `running` set и semaphore ограничивают работу instance.
- Общий per-owner advisory transaction lock в `YandexMailService` предотвращает одновременные connect/verify/sync/revoke в manual/auto и на нескольких backend instances.
- Lock ожидание использует `pg_try_advisory_xact_lock` с короткими retry, не удерживая connection между попытками.
- PostgreSQL UID cursor и unique constraints — источники идемпотентности. In-memory running/backoff state не является источником истины.
- `AIRequest` ledger ограничивает каждую фактическую provider attempt; сохраненный анализ повторно не списывается.

## Retry и restart

- Provider/IMAP/DB/temporary failures получают bounded exponential backoff: base 30 секунд, max 1800 секунд по умолчанию.
- Успешная sync сбрасывает backoff. Revoked connections пропускаются query и не получают новых paid calls.
- После restart scheduler повторно читает candidates/cursor из PostgreSQL. Backoff timestamps не обязаны быть durable и не влияют на целостность данных.
- `asyncio.CancelledError` не превращается в retry. Lifespan отменяет tasks и ожидает их завершения, после чего advisory transaction/connection/provider закрываются.

## API и UI

Additive read-only `GET /api/v1/integrations/yandex/scheduler`:

```json
{
  "enabled": false,
  "active": false,
  "interval_seconds": 300,
  "max_concurrent_syncs": 2
}
```

`enabled` отражает configuration, `active` дополнительно требует GigaChat и PostgreSQL. Frontend показывает это состояние и существующие `status`, `detail`, `last_sync_at`, не ожидая progress или internal cursor.

## Resource budget

- Default 2 concurrent sync на instance, каждая использует DB lock connection и repository session только на необходимое время.
- Waiting lock не удерживает pool connection между попытками.
- IMAP batch ограничен 50, provider timeout сохраняется, AI per-minute/daily budgets обязательны.
- Логи содержат только operation/error type без credentials, subjects, content или AI responses.

## Проверки

- Default disabled и scheduler status.
- Idempotent repeat, revoked skip, retry/backoff и AI budget.
- Bounded concurrency, два scheduler instances и verify/revoke race.
- Cancellation/retry и tenant/owner isolation.
- Frontend status, backend unit/PostgreSQL, full Playwright, Docker/Compose/CI.

## Production rollout

Не включать automatic sync до завершения `docs/LIVE_ACCEPTANCE_TESTING.md` и отдельного разрешения владельца. Включение — configuration-only операция после backup и resource review, без новых release artifacts по умолчанию.
