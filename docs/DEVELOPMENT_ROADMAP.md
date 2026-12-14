# Development Roadmap

Актуализировано: 14.12.2026. Организация: Kimi ведет integration/RC6/RC7/CI, Claude Code ведет RC8 и ранее реализованный RC5 scope.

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

## 6. Этап E — RC3 preparation (live functional PASS, исторический процессный FAIL)

09.12.2026 локально подтверждены GigaChat OAuth/TLS/structured output, real IMAP verify, два synthetic письма, PostgreSQL/Dashboard, repeat без дублей, budget 429 и revoke. Однако повторные sync при отладке и очистка `AIRequest` привели к фактическому превышению общего лимита трех completions; точное число неизвестно. Это отдельный процессный FAIL, а не успешный acceptance.

Текущая regression/documentation ветка исправляет Unicode smoke output и wrapped IMAP error handling. Получены **90 backend + 78 frontend unit**, **18 Playwright passed + 4 live skipped**, Docker/Compose/audit PASS. Подробности и границы проверки — `docs/LIVE_ACCEPTANCE_TESTING.md`.

MR !24 устраняет техническую причину повторного превышения: opt-in persistent counter на уровне completion HTTP, общий для standalone/application, с cross-process locking и fail-closed behavior. Получены **75 backend unit + 28 PostgreSQL integration = 103 passed**, включая parallel processes, 401 retry, HTTP 503, corruption/restart и `TRUNCATE ai_requests`. Реальные API не вызывались; исторический FAIL не переклассифицируется.

Ветка `feat/kimi/rc3-release-preparation` добавляет GigaChat-specific Linux CA bundle, reproducible offline build/manifest/checksums и RC2→RC3 upgrade/rollback runbook. Полный audit: **77 backend unit + 28 integration = 105**, **78 frontend unit**, **18 Playwright + 4 live skipped**, Docker TLS trust/image checks PASS. Release tag/deployment не выполняются.

До выпуска RC3:

- завершить audit и offline release artifacts без release tag/deployment;
- MR !22 с regression fixes и документацией объединен: `42565c1c67c56ebb1be84215bd94d634dcdaa433`; MR pipeline `3175214219` и main pipeline `3175233921` успешны;
- GitHub mirror автоматически синхронизирован с `42565c1c67c56ebb1be84215bd94d634dcdaa433`;
- отдельное решение владельца о новом controlled acceptance с новым лимитом либо принятии результата;
- только после отдельного разрешения — release tag и offline VPS deployment;
- production scheduler остается выключенным.

## 7. RC4 Calendar — локальная разработка без VPS blocker

RC3 `v0.1.0-rc3` выпущен на `14d3f535071639507a0cc4f9c66c126df541e6f0`; artifacts сохранены, тег не изменяется. VPS deployment отложен и не блокирует RC4.

Независимые MR:

1. Local demo launcher и roadmap;
2. Calendar architecture + read-only Yandex CalDAV provider — реализовано в `feat/kimi/calendar-provider`, 6 provider contract tests, Issue #6;
3. PostgreSQL sync/scheduler — `20261210_0003_rc4_calendar.py`, Issue #6, manual/auto sync, updates/deletions, 85 unit + 32 PostgreSQL integration;
4. Frontend calendar day/week/upcoming/conflicts — `feat/kimi/calendar-frontend`, 84 Vitest + 20 Playwright + 4 live skipped;
5. AI semantic analysis + общий mail/calendar Dashboard — `feat/kimi/calendar-ai-dashboard`, 85 backend unit + 33 PostgreSQL integration, 85 Vitest + 20 Playwright;
6. Full regression, RC4 docs и live acceptance protocol — `feat/kimi/rc4-final-regression`, 223 local tests passed, live Yandex NOT TESTED. Отдельно: self-hosted project runner и CI optimization без потери обязательных проверок; merge только после реально успешного CI.

RC5 handoff для Claude: `docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md`, только план/фактический Calendar API без реализации Telegram.

Детерминированные conflicts/workload/deadlines вычисляются кодом без AI budget. Mock calendar не считается live integration. Production auto sync остается disabled.

## 8. RC5 Telegram — Claude Code

Claude Code параллельно отвечает за Telegram transport, account linking, notification outbox/worker, bot commands, digests и notification settings. Kimi не реализует этот scope и не объединяет Claude MR. Общие API/PostgreSQL/Alembic/scheduler/source-event changes фиксируются в Issues с уникальными migration IDs. После RC4 предоставляется фактический calendar notification contract для Claude.

## 9. RC6 Semantic memory — isolated provider candidate

`docs/architecture/RC6_SEMANTIC_MEMORY.md` фиксирует PostgreSQL source of truth, optional Qdrant payload tenant partition, managed/local embeddings, incremental index/delete/rebuild и resource limits. Draft MR **!45** (`feat/kimi/rc6-semantic-providers`) основан на проверенном RC4+RC5 integration и включает !34 architecture без изменения `main`; после integration merge MR retarget на main, merge только после green CI.

Реализованы GigaChat Embeddings adapter, persistent/in-memory embedding budget, Qdrant collection/index/Query/Scroll adapter, stable segment-aware IDs, bounded retry/concurrency, mocks и metrics. Mock HTTP и disposable Qdrant tests подтверждают contracts/tenant isolation; real GigaChat Embeddings не вызывались. Production Qdrant, PostgreSQL mappers/outbox/worker и public search API отсутствуют.

`docs/architecture/RC6_RC8_INDEXING_CONTRACT.md` и Issue #13 фиксируют порядок RC8 schema → RC6 indexing outbox и stable `recording_id/segment_id/item_id`. `docs/RC8_SEMANTIC_HANDOFF.md` — следующий этап Claude без изменения его веток Kimi.

## 10. RC7 Dialogue assistant — architecture only

`docs/architecture/RC7_DIALOGUE_ASSISTANT.md` задает read-only RAG: tenant-safe retrieval, PostgreSQL fresh re-read, source citations/timecodes, prompt-injection isolation, bounded history/context и отдельные embedding/completion budgets. Полномасштабная реализация начинается после RC6 persistence/search stabilization. RC8 остается зоной Claude.

## 11. Definition of Done

Готово = соответствующий небольшой MR + self-review + tests на итоговом diff + актуальные docs + зеленый CI + merge в пределах разрешения + обновленный `main` и mirror check. Mock-tested не называть live-подтвержденным; endpoint не называть завершенным пользовательским сценарием.
