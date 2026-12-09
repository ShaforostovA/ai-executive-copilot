# Development Roadmap

Актуализировано: 09.12.2026. Организация: Kimi временно ведет полный цикл разработки; Claude Code может быть повторно подключен позже через отдельные ветки.

## 1. Завершенная база

- MR !1–!9: FastAPI, GigaChat provider, PostgreSQL/auth, React workflow, public MVP safeguards и release/VPS preparation.
- MR !10: offline deployment.
- MR !11: общий bootstrap и API contract.
- MR !12: надежная ручная Yandex sync — cursor, idempotency, advisory lock, cancellation/pool/save failure tests.
- MR !13–!14: frontend Yandex integration UI и чистый dependency audit.
- MR !15: актуальное состояние vertical slice.
- MR !16: integration lifecycle — `credentials_configured`, independent IMAP verify, reconnect/revoke, error states и lifecycle locking.

Повторно реализовывать эти задачи не требуется. Mock-tested ручной сценарий не считается live acceptance.

## 2. Этап A — frontend verification (реализовано в `feat/kimi/yandex-verify-ui`)

Отдельный frontend MR:

- typed `credentials_configured` и `POST /api/v1/integrations/yandex/verify`;
- кнопка «Проверить подключение» без GigaChat/AI budget;
- различение revoked/unverified/connected/degraded/error без парсинга `detail`;
- последняя успешная sync, reconnect/replace/revoke, ошибки 429/502/503;
- сохранение Claude UI и добавление unit + desktop/mobile Playwright.

Критерий: local backend + PostgreSQL + mock IMAP/GigaChat воспроизводят login → connect → verify → sync → Dashboard.

## 3. Этап B — Dashboard (реализовано в `feat/kimi/dashboard-attention-view`)

Отдельный full-stack MR при необходимости:

- согласовать и реализовать #4: additive source type/title в `AttentionItem` через существующий SQL join, без N+1;
- группировка по приоритету, фильтры важности/источника и поиск по доступным событиям;
- summary, importance reason, next step, internal source и безопасная external link только при реальном HTTPS URL;
- loading/error/empty states, responsive navigation, unit + Playwright;
- backward-compatible API без фиктивных данных или неработающих controls.

## 4. Этап C — live acceptance preparation (реализовано в `feat/kimi/live-acceptance-runbook`)

Отдельный documentation MR `docs/LIVE_ACCEPTANCE_TESTING.md`:

- preconditions, отдельные technical accounts/secrets только через защищенный env;
- TLS verification, GigaChat OAuth и structured output compatibility;
- один synthetic paid completion только после разрешения;
- read-only IMAP verification, sync artificial messages, AI/PostgreSQL/Dashboard, repeat idempotency, budget и revoke;
- точные команды, ожидаемые результаты, диагностика и откат доступа.

Реальные API не вызывать до отдельного разрешения владельца.

## 5. Этап D — automatic Yandex sync (реализовано в `feat/kimi/yandex-auto-sync`)

Сначала зафиксировать architecture decision в GitLab Issue и `docs/architecture/`.

Предпочтительный минимум без Redis/Celery:

- bounded async scheduler в FastAPI lifespan, default disabled;
- настраиваемые interval/batch/concurrency, малое fixed resource budget для VPS 2 vCPU/3.8 GiB;
- общий per-owner advisory lock для manual/auto и нескольких backend instances;
- bounded retry/backoff без неограниченных paid calls, cursor/AI budget/idempotency из !12;
- revoked skip, restart recovery по PostgreSQL state, graceful cancellation;
- безопасный scheduler status для frontend через additive read-only API;
- unit/PostgreSQL/multi-instance/cancellation tests и frontend status tests.

Production auto sync остается выключенной до успешного live acceptance.

## 6. Этап E — release candidate (mock MVP candidate готов, live acceptance владельца ожидается)

После merged mock vertical slice и scheduler:

- полный backend/frontend/Playwright/Docker/Compose/audit/CI suite;
- актуальные CURRENT_STATE/HANDOFF/API_CONTRACT/ROADMAP;
- GitHub mirror check;
- live acceptance владельцем по runbook;
- только после отдельного разрешения — release tag и offline VPS deployment.

## 7. После Yandex MVP

Отдельными discovery/MR: Календарь, Telegram, Qdrant, AI-чат и стенографист. Не начинать их ценой незавершенной надежности и acceptance основного сценария.

## 8. Definition of Done

Готово = соответствующий небольшой MR + self-review + tests на итоговом diff + актуальные docs + зеленый CI + merge в пределах разрешения + обновленный `main` и mirror check. Mock-tested не называть live-подтвержденным; endpoint не называть завершенным пользовательским сценарием.
