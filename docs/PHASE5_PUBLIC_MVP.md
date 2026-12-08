# Phase 5 — Public MVP safeguards, Yandex Mail и production preparation

> Исторический отчет этапа. Актуальное состояние проекта и staging: `docs/CURRENT_STATE.md`.

## LIVE GigaChat

LIVE provider отключен по умолчанию (`COPILOT_GIGACHAT_ENABLED=false`) и требует credentials только из защищенного env/secret manager. Frontend получает только typed API responses и никогда не получает GigaChat credentials.

Provider сохраняет OAuth cache, UUID4 RqUID, TLS verification, timeout, 401 refresh, 429/5xx/network/validation errors. Workflow доступен только с серверной сессией и принимает только LIVE provider result. DEMO не используется как fallback.

Платные запросы ограничены двумя механизмами:

- PostgreSQL `ai_requests`: per-owner per-minute и UTC daily limits с transactional advisory lock;
- idempotent replay возвращает сохраненный анализ без нового provider call.

`POST /api/v1/analysis/run` возвращает `429` при исчерпании budget. Настройки: `COPILOT_GIGACHAT_REQUESTS_PER_MINUTE`, `COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT`.

Ручной smoke `backend/scripts/gigachat_smoke.py --confirm-live` дополнительно требует `COPILOT_GIGACHAT_ENABLED=true` и выполняет один synthetic analysis. Он не запускался; реальные платные запросы запрещены без разрешения.

## Security

- Все mutating `/api/*` запросы требуют browser `Origin` из `COPILOT_ALLOWED_ORIGINS`; остальные получают `403 csrf_rejected`.
- CORS использует explicit origins, credentials и ограниченные methods/headers, без wildcard.
- Login ограничен per-IP sliding window (`COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS` в минуту).
- Cookie остается HttpOnly/SameSite=Lax и Secure в production.
- Expired server sessions удаляются maintenance loop с настраиваемым `COPILOT_SESSION_CLEANUP_INTERVAL_SECONDS`.
- Production запрещает DEMO repository и insecure cookie; synthetic seed не имеет встроенного пароля и отклоняет production.
- Migration `20261126_0002` добавляет AI usage и encrypted integration credentials.

## Yandex Mail

Реализация находится в `infrastructure/yandex_imap.py` и `services/yandex_mail.py`.

- `imaplib.IMAP4_SSL` с `ssl.create_default_context()` и системной проверкой сертификата.
- Отдельный app password или поддерживаемые провайдером credentials; plaintext password не хранится в БД.
- Credentials сериализуются и шифруются Fernet ключом `COPILOT_CREDENTIAL_ENCRYPTION_KEY`; ciphertext находится в `integration_credentials`.
- `SELECT folder readonly=True`; разрешены только папки из `COPILOT_YANDEX_ALLOWED_FOLDERS` (default `INBOX`).
- UID SEARCH/FETCH по UIDVALIDITY + UID cursor, incremental sync и bounded batch.
- Plain-text extraction, synthetic tests без реального mailbox.
- Идемпотентный source import и deterministic source UUID; повтор не создает дубликат и не вызывает AI повторно.
- Tenant/owner filters применяются к connection, credentials, source и analysis.
- Новые сообщения передаются в общий `AnalysisWorkflowService.run_source` и появляются в PostgreSQL Dashboard как LIVE.
- Revoke удаляет ciphertext/provider account, очищает cursor/last_sync и переводит integration в `NOT_CONFIGURED + credentials_configured=false`; импортированные сообщения не выдаются за удаленные.
- Replace всегда обновляет ciphertext, сбрасывает cursor/last_sync и устаревший detail; `NOT_CONFIGURED + credentials_configured=true` означает сохраненные, но еще не проверенные credentials.
- `POST /api/v1/integrations/yandex/verify` независимо от GigaChat проверяет только IMAP login + read-only folder, без UID SEARCH/FETCH и AI budget. Имеет per-owner rate limit.
- IMAP auth failure сохраняет `ERROR`, временная IMAP/network ошибка — `DEGRADED`; `last_sync_at` остается временем последней полностью успешной sync. AI/provider/budget failures не меняют mailbox status.
- Connect/verify/sync/revoke для одного organization/owner сериализуются PostgreSQL advisory transaction lock на отдельном connection; commits repository не освобождают acquired lock преждевременно. Ожидание использует `pg_try_advisory_xact_lock` с короткими retry, поэтому waiting request не удерживает DB connection между попытками; exception/cancellation освобождает transaction и connection.
- Cursor продвигается после каждого успешно обработанного сообщения в UID-порядке. При IMAP/provider/budget/save failure он остается на последнем успешном UID; сохраненный source без analysis повторно обрабатывается без дубликата.
- GigaChat rate limit и AI budget возвращают `429`; GigaChat/provider validation failures — `503 Analysis provider could not produce a validated result.`; IMAP authentication — `502`, mailbox/configuration failures — `503` с прежними response shapes.
- AI calls имеют at-least-once semantics. Если GigaChat ответ получен, но сохранение analysis не удалось, cursor не продвигается и retry выполняет новый provider call: каждая фактическая попытка списывает один AI budget item. Durable exactly-once для внешнего paid API невозможно гарантировать только текущей PostgreSQL transaction.

Protected endpoints:

- `POST /api/v1/integrations/yandex/connect`;
- `POST /api/v1/integrations/yandex/verify`;
- `POST /api/v1/integrations/yandex/sync`;
- `DELETE /api/v1/integrations/yandex`.

Реальные почтовые аккаунты не подключались. Mock IMAP tests проверяют encryption, allowed folder, verification без message fetch/AI, sync, AI analysis, idempotent repeat, dashboard LIVE, cross-tenant denial, replace и revoke. PostgreSQL tests проверяют partial provider failure, contiguous cursor, retry без потерь/дублей, concurrent sync/cancellation, connection pool contention, post-provider save failure, AI budget, lifecycle/error states и tenant/owner isolation.

### Ссылка на исходное письмо

Исследование 07.12.2026 не подтвердило документированного преобразования IMAP `UIDVALIDITY:UID` в Yandex web deep link. В наблюдаемых публичных примерах web URL использует числовой UID аккаунта и внутренний `#message/<id>`, который не совпадает с IMAP UID. Поэтому `source_url` остается `null`: подстановка IMAP UID в параметр аккаунта или выдуманный fragment создала бы неверную ссылку. Для формирования deep link требуется отдельная проверка на техническом mailbox после разрешения владельца либо документированный provider identifier.

## CI и воспроизводимость

- `backend/requirements.lock` фиксирует runtime/dev dependencies и используется как constraint в Docker и CI.
- `backend:test:postgresql` запускает disposable PostgreSQL integration suite.
- `frontend:e2e` изолированно устанавливает Node 22 и Chromium, запускает PostgreSQL 17, migrations, synthetic seed, FastAPI и Playwright desktop/mobile tests.
- Frontend lint/typecheck/unit/build и npm lockfile остаются обязательными checks.
- `.dockerignore` исключает secrets, VCS, virtualenvs, node_modules, test artifacts и backups из Docker build context.

## Production preparation

`infra/compose.prod.yml` содержит PostgreSQL 17, one-shot Alembic migrate, FastAPI, frontend Nginx и Caddy HTTPS. Публичны только 80/443; PostgreSQL internal-only. Настроены named volumes, healthchecks, memory limits для Ubuntu 4 GB RAM и production Secure cookies/origins.

- Frontend image: `frontend/Dockerfile`, SPA/PWA + `/api` proxy в `frontend/nginx.conf`.
- HTTPS: `infra/Caddyfile`, DOMAIN/ACME_EMAIL из защищенного env.
- Единый безопасный template: `.env.example`; реальный `.env.production` должен быть вне Git с `chmod 600`.
- Backup/restore: `infra/scripts/backup_postgres.sh`, `infra/scripts/restore_postgres.sh`.
- Deploy/rollback/restore: `docs/PRODUCTION_RUNBOOK.md`.

Production images и Compose config проверяются локально с фиктивными значениями. VPS, DNS, firewall, restore и реальные API не запускались.
