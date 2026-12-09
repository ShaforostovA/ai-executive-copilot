# Handoff — единый агент разработки

Дата: 09.12.2026.

База: `origin/main@b2a7358365f2b006e5fd5c8428081b4e0db26a1b` плюс `feat/kimi/mvp-candidate-handoff`.

## 1. Организация разработки

Kimi K3 Pro временно является единственным AI-агентом и отвечает за backend, frontend, UI/UX, архитектуру, БД, интеграции, безопасность, tests, CI/CD, документацию и подготовку deployment.

Claude Code временно не участвует. Его реализация frontend !13 и dependency fix !14 сохраняется и продолжается без переписывания. Повторное подключение Claude в будущем допускается через отдельные feature-ветки и согласование API.

## 2. История MR

- **!10 merged** — offline staging deployment, merge `6890385019ec886e4da3154e42e794de8ed52043`.
- **!11 merged** — общая командная документация, merge `16e6d23bdd50535f351437ca76c1077b01369b46`.
- **!12 merged** — Yandex sync reliability, merge `9a949d2cd6d9cdc0f493647e4b9866a011238a40`.
- **!13 merged** — frontend Yandex integration UI от Claude, merge `4e17efbde0a5f027d848a4e12e32928c520d9858`.
- **!14 merged** — frontend dependency remediation, merge `a1e70f6f124861bd70919e1145729d361f32953e`.
- **!15 merged** — актуальное состояние vertical slice, merge `67bfb336afa529207c0abbc4b477c67dbc44f580`.
- **!16 merged** — integration lifecycle, merge `72504b3c373f401e821a066a2f65bd9fb6453fdc`; конфликт HANDOFF с !15 разрешен с сохранением истории и результатов lifecycle.
- **!17 merged** — independent verification UI, merge `1cc4d75c781de424cc9b4bdb73ef4c36c6d71001`.
- **!18 merged** — Dashboard attention filters, merge `72a7139295bd78703bab527d508997ed56851aec`.
- **!19 merged** — live acceptance protocol, merge `f17afd3e1ff0f990b7e82703b2efc0b988a5f691`.
- **!20 merged** — bounded automatic sync, merge `b2a7358365f2b006e5fd5c8428081b4e0db26a1b`.
- **Текущая ветка** — `feat/kimi/mvp-candidate-handoff`: финальный протокол MVP candidate.

Все перечисленные pipelines были успешны. Force push, direct push в `main`/GitHub и VPS actions не использовались. Новый релиз/tag не создавался.

## 3. Реализованный lifecycle !16

- `IntegrationStatus.credentials_configured` различает revoked (`NOT_CONFIGURED + false`) и сохраненные, но не проверенные credentials (`NOT_CONFIGURED + true`).
- `POST /api/v1/integrations/yandex/verify` выполняет только IMAP login + read-only `SELECT`, без UID SEARCH/FETCH, GigaChat и AI budget; per-owner rate limit.
- Replace обновляет ciphertext и сбрасывает cursor/`last_sync_at`/stale detail; revoke удаляет ciphertext/provider account.
- IMAP auth failure → `ERROR`, временные IMAP/network failures → `DEGRADED`; AI/provider/budget failures не меняют mailbox status.
- `last_sync_at` обновляется только после полностью успешной sync.
- Connect/verify/sync/revoke используют общий per-owner advisory lock; exception/cancellation освобождает transaction/connection, waiting requests не удерживают pool connection между попытками.
- API_CONTRACT обновлен без нарушения существующих shapes; additive поле может игнорироваться прежним frontend.

Проверки !16: **57 unit + 22 PostgreSQL integration = 79 backend tests**, включая connect→sync→replace, connect→revoke→connect, verify↔revoke race, encryption, AI budget и tenant/owner isolation. Email/app password отсутствуют в ciphertext, responses, safe details и логах verify.

Контракт был заранее зафиксирован в Issues #1–#3; комментарии с реализацией и tests добавлены.

## 4. Предыдущая надежность sync

- Per-message contiguous cursor, idempotent replay и безопасный partial retry.
- AI calls — at-least-once; каждая фактическая provider attempt списывает budget, сохраненный анализ повторно не списывается.
- Concurrent sync не создает duplicate paid analysis; `pool_size=2`, cancellation и post-provider save failure покрыты tests.
- `docs/API_CONTRACT.md` соответствует фактическим HTTP-кодам.

## 5. Automatic sync и следующие этапы

После !17–!19 frontend verification, Dashboard filters и live protocol завершены. Scheduler реализован по `docs/architecture/YANDEX_AUTO_SYNC.md` и Issue #5: bounded asyncio в FastAPI lifespan без Redis/Celery, interval 300s, batch 50, max 2 concurrent, bounded retry/backoff, revoked skip, cancellation/restart safety. Общий per-owner advisory lock покрывает manual/auto и несколько backend instances. `GET /integrations/yandex/scheduler` и frontend показывают enabled/active/interval. Production Compose явно сохраняет auto sync disabled.

Проверки: **61 backend unit + 27 PostgreSQL integration = 88**, **78 frontend unit**, **18 Playwright**, включая idempotency, backoff, bounded concurrency, два scheduler instances, cancellation и AI budget.

Финальная проверка merged main завершена: **61 backend unit + 27 PostgreSQL integration = 88**, **78 frontend unit**, **18 Playwright**, Ruff/ESLint/TypeScript/compileall/pip check, оба Docker builds, dev/prod Compose и `npm audit 0`. Issues #1–#5 закрыты. GitHub mirror совпадает с main после !20.

MVP candidate готов к live acceptance владельца. Следующие действия только владельца: technical accounts/secrets через защищенный env, выполнение `docs/LIVE_ACCEPTANCE_TESTING.md`, затем отдельное решение о release tag и offline deployment. Автоматическая sync production остается выключенной до live acceptance.

После каждого следующего этапа обновлять CURRENT_STATE/HANDOFF/API_CONTRACT/ROADMAP и полный merged suite.

Остаются: #4, Yandex deep link (`source_url=null`), live acceptance и scheduler. Реальные GigaChat/IMAP и production VPS запрещены до отдельного разрешения владельца.

## 6. Как продолжить

1. Прочитать `AGENTS.md` и актуальные обязательные документы.
2. Обновить `origin/main`, проверить фактические MR/issues и не полагаться только на этот SHA.
3. Продолжать существующий код Claude/Kimi без переписывания; создавать отдельные небольшие feature-ветки.
4. Не выдавать mock-tested vertical slice за live MVP, не логировать credentials и не генерировать фиктивные ссылки.
5. Merge только в пределах явного разрешения владельца, после self-review, отсутствия конфликтов и зеленого CI.
