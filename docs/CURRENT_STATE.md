# Фактическое состояние проекта

Дата актуализации: 09.12.2026.

База: `origin/main@b2a7358365f2b006e5fd5c8428081b4e0db26a1b` плюс `feat/kimi/mvp-candidate-handoff`.

Предыдущие аудиты Phase 0 и team bootstrap сохранены в Git history. История реализации — `docs/PHASE1_BACKBONE.md` … `docs/PHASE5_PUBLIC_MVP.md`, release runbook и MR !1–!14.

## 1. Краткий вывод

В `main` объединены offline deployment, командная документация, надежная ручная Yandex sync, frontend подключения интеграций и исправление frontend dependencies.

**Mock-tested ручной vertical slice собран:** login → Yandex connect → independent IMAP verify → sync → AI workflow → PostgreSQL → Dashboard → source/revoke. Надежность backend подтверждена PostgreSQL tests, UI — unit tests и Playwright route mocks, полный local mock-provider E2E — реальными FastAPI/PostgreSQL.

**MVP candidate готов к реальным приемочным испытаниям:** login → connect → independent verify → sync → mock AI workflow → PostgreSQL → Dashboard → source → repeat без дублей → revoke воспроизводится локально. Automatic sync также покрыта mock tests и выключена по умолчанию.

**До production release остается:** live acceptance владельца по `docs/LIVE_ACCEPTANCE_TESTING.md`, отдельное решение о deep link и production rollout. Mock providers не подтверждают реальные GigaChat/Yandex.

## 2. Git и Merge Requests

MR !1–!20 объединены. Новый релиз/tag после `v0.1.0-rc2` не создавался; release commit тега остается `59ea315`.

| MR | Результат | Merge commit | Финальный pipeline |
|---|---|---|---|
| !10 — offline staging deployment | merged | `6890385019ec886e4da3154e42e794de8ed52043` | [#3120419371](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3120419371) — success |
| !11 — team bootstrap | merged после обычного merge с !10 | `16e6d23bdd50535f351437ca76c1077b01369b46` | [#3164394662](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164394662) — success |
| !12 — Yandex sync reliability | merged после дополнительного review | `9a949d2cd6d9cdc0f493647e4b9866a011238a40` | [#3164483133](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164483133) — success |
| !13 — Yandex integration UI | merged параллельным frontend-разработчиком | `4e17efbde0a5f027d848a4e12e32928c520d9858` | [#3164469339](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164469339) — success |
| !14 — frontend audit dependencies | merged | `a1e70f6f124861bd70919e1145729d361f32953e` | [#3164467757](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164467757) — success |
| !15 — vertical slice handoff | merged | `67bfb336afa529207c0abbc4b477c67dbc44f580` | [#3167920739](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3167920739) — success |
| !16 — integration lifecycle | merged после разрешения HANDOFF conflict и review | `72504b3c373f401e821a066a2f65bd9fb6453fdc` | [#3173222581](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173222581) — success |
| !17 — independent verification UI | merged | `1cc4d75c781de424cc9b4bdb73ef4c36c6d71001` | [#3173617447](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173617447) — success |
| !18 — Dashboard attention filters | merged | `72a7139295bd78703bab527d508997ed56851aec` | [#3173704763](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173704763) — success |
| !19 — live acceptance protocol | merged | `f17afd3e1ff0f990b7e82703b2efc0b988a5f691` | [#3173800142](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173800142) — success |
| !20 — bounded automatic sync | merged | `b2a7358365f2b006e5fd5c8428081b4e0db26a1b` | [#3174548178](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3174548178) — success |

Force push и прямой push в `main`/GitHub не использовались. VPS и реальные GigaChat/IMAP API не вызывались.

## 3. Готовность по функциям

| Функция | Фактическое состояние | Доказательство / ограничение |
|---|---|---|
| FastAPI / security / typed errors | Реализовано | Request IDs, CORS/CSRF, rate limits, `/healthz`, `/readyz` |
| PostgreSQL 17 / SQLAlchemy / Alembic | Реализовано | 22 integration tests; downgrade base + upgrade head |
| Server auth и tenant/owner isolation | Реализовано | Integration + browser tests; server session hash и owner filters |
| React / TypeScript / Vite / PWA | Реализовано | 76 unit tests, production build, responsive UI |
| Dashboard | Реализовано и mock-tested | Priority groups, source/importance filters, search, summary/reason/action, source detail, empty/error/loading states |
| Yandex integration UI | Реализовано и mock-tested | Connect/verify/update password/sync/revoke, `credentials_configured`, lifecycle/error states, Dashboard refresh |
| Ручная Yandex sync API | Реализовано и укреплено | Per-message cursor, retry, concurrency lock, typed GigaChat/IMAP errors |
| GigaChat OAuth/provider | Mock-tested, live не подтвержден | Structured output, token lifecycle, budget; реальных вызовов не было |
| Yandex IMAP adapter | Mock-tested, live не подтвержден | TLS/read-only/UID cursor; реальный mailbox не вызывался |
| Автоматическая Yandex sync | Реализована и mock-tested, **production default disabled** | Bounded FastAPI scheduler, interval/backoff/concurrency, manual+multi-instance lock, revoked skip, cancellation, read-only status |
| Открытие исходного письма | **Частично** | Internal source detail работает; Yandex `source_url=null`, UI корректно показывает отсутствие ссылки |
| AI usage budget | Реализовано | Per-owner limits, replay без списания, каждая фактическая provider attempt учитывается |
| Offline deployment | Реализовано в `main` | `docs/OFFLINE_DEPLOYMENT.md`, `infra/scripts/offline_load.sh`; VPS здесь не менялся |
| Frontend dependencies | Исправлено | `cross-spawn`/`minimatch` обновлены; `npm audit` — 0 vulnerabilities |
| Calendar / Telegram / Qdrant / AI chat / стенографист | Не реализованы | Последующие этапы после Yandex MVP |

## 4. Надежность ручной синхронизации !12

- `GigaChatError`/`AnalysisWorkflowError` → `503 Analysis provider could not produce a validated result.`; GigaChat rate limit и AI budget → `429`; IMAP auth/network semantics сохранена.
- Cursor сохраняется после каждого успешно обработанного сообщения в UID-порядке. При IMAP/provider/budget/save failure он остается на последнем успешном UID.
- Повтор после частичного batch не создает дубликаты и не теряет сообщения; idempotent replay не вызывает provider.
- Concurrent sync одного organization/owner сериализуется PostgreSQL advisory transaction lock на отдельном connection.
- Ожидание lock использует `pg_try_advisory_xact_lock` с короткими retry, поэтому waiting request не удерживает connection между попытками. Tests с `pool_size=2` и cancellation подтверждают освобождение lock/connection и отсутствие deadlock.
- AI calls имеют **at-least-once semantics**. Если provider ответ получен, но analysis не сохранился, cursor не продвигается, retry вызывает provider снова и каждая фактическая попытка списывает один budget item. PostgreSQL transaction не обеспечивает exactly-once внешнего paid API.
- Публичные endpoints и request/response shapes не изменены; `docs/API_CONTRACT.md` соответствует фактическим HTTP-кодам.

## 5. Финальная проверка merged `main`

Среда: Windows, Python 3.13.17 venv, Node.js 24.12.0/npm 11.7.0, Docker Engine 29.10.1 linux/amd64. CI/Docker baseline — Python 3.13 и Node 22.

| Проверка | Результат |
|---|---|
| Backend compileall, Ruff check/format, `pip check` | PASS; 65 файлов formatted |
| Backend unit | **61 passed** |
| PostgreSQL 17 integration | **27 passed** |
| **Backend всего** | **88 passed** |
| Frontend ESLint / TypeScript | PASS |
| Frontend Vitest | **78 passed** в 10 files |
| Playwright desktop/mobile | **18 passed**: 4 real-backend auth + 12 Yandex route-mock + 2 полных local mock-provider vertical slice |
| Vite/PWA production build | PASS, 6 precache entries |
| Backend и frontend Docker builds | PASS |
| `npm audit` | **0 vulnerabilities** |
| `git diff --check`, Markdown links, conflict scan | PASS |

Одноразовые PostgreSQL containers и API остановлены/удалены. Live GigaChat, реальный IMAP и VPS не вызывались. Сохраняется известный некритичный Starlette TestClient deprecation warning.

## 6. Внешний staging

Read-only проверка 07.12.2026 подтвердила React login, `/healthz status=ok` и `/readyz database=ok` на `https://mariandr.ru`.

Последующие merges !10–!14 **не разворачивались** в рамках этой работы. Нельзя считать текущий `main` автоматически развернутым на VPS. Production credentials, локальный Caddy override и состояние контейнеров не запрашивались и не изменялись.

## 7. Оставшиеся задачи и блокеры

- GitLab #1–#3: закрыты реализацией !16 и frontend verification из текущей ветки.
- GitLab #4: реализовано в текущей ветке — additive `source_type`/`source_title` через существующий join, без N+1.
- Документированного mapping IMAP UID → Yandex web message ID не найдено; `source_url` остается `null`, фиктивные ссылки запрещены.
- Scheduler реализован по `docs/architecture/YANDEX_AUTO_SYNC.md`: без Redis/Celery, default disabled, max 2 concurrent, retry/backoff, restart/multi-instance/cancellation tests. Включение production требует live acceptance и отдельного решения владельца.
- Live acceptance protocol подготовлен в `docs/LIVE_ACCEPTANCE_TESTING.md`: один standalone completion + максимум 2 sync completions, third budget block, TLS/structured output/IMAP/Dashboard/revoke. Сам live запуск требует отдельного разрешения владельца и technical accounts.
