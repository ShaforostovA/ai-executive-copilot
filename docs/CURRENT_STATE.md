# Фактическое состояние проекта

Дата аудита: 07.12.2026.

Базовый код: `origin/main`, commit `59ea315e33b469693dddf9d604b8f575d61f1caf`, annotated tag `v0.1.0-rc2`. Аудит и документация выполняются в `feat/kimi/team-bootstrap`; функциональный код ветка не меняет.

Предыдущий Phase 0 audit от 25.11.2026 был исторически верен для commit `26ebfa6`, но устарел после merge Phase 1–7. История реализации сохранена в `docs/PHASE1_BACKBONE.md` … `docs/PHASE5_PUBLIC_MVP.md`, release runbook и Git history.

## 1. Краткий вывод

В `main` находится проверенный локальный MVP foundation: FastAPI, PostgreSQL 17, Alembic, server cookie auth, tenant/owner isolation, React Dashboard/source detail, mock-tested GigaChat и Yandex IMAP workflow, security safeguards, CI и production deployment artifacts.

**Сквозной MVP еще не завершен.** В браузере нет подключения Yandex и запуска sync; автоматической синхронизации нет; Yandex source не содержит внешней ссылки на письмо; реальные GigaChat и Yandex не подтверждены. Публичный staging открывает React login и отвечает healthy/ready, но это не доказывает работу live-интеграций.

## 2. Git, MR и pipelines

- `main` и `origin/main` совпадают на `59ea315`; рабочий каталог до bootstrap был чистым.
- `v0.1.0-rc2` указывает на тот же release commit. Предыдущий тег — `v0.1.0-rc1` (`0ded031`).
- MR !1–!9 объединены.
- **MR !10 открыт**, `mergeable`: `feat/offline-staging-release` → `main`, commit `9b3319dc3548677065a0462187cc561cfa0a9d93`. Добавляет offline deployment docs/script, не входит в `main`.
- После !10 более новых веток и MR в GitLab API не обнаружено.
- [Pipeline !10 #3120419371](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3120419371) — `success`.
- [Pipeline `main` #3120373968](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3120373968) и [tag pipeline #3120375179](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3120375179) — `success`.
- Прямых обращений к GitHub и push в зеркало не выполнялось.

Ссылки на MR: [!10 — offline staging deployment](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/merge_requests/10).

## 3. Готовность по функциям

| Функция | Фактическое состояние | Доказательство / ограничение |
|---|---|---|
| FastAPI backbone | Реализован | Request IDs, typed errors, CORS/CSRF, `/healthz`, `/readyz` |
| PostgreSQL 17 / SQLAlchemy / Alembic | Реализован | 12 integration tests; downgrade base + upgrade head в fixtures |
| Server auth / cookie sessions | Реализован | Login/logout/me, scrypt, session token hash, cleanup loop; integration + E2E |
| Tenant/owner isolation | Реализован в repository paths | Integration tests для разных owners/organizations |
| React / TypeScript / Vite / PWA | Реализован | Login, Dashboard, source detail, responsive UI; lint/typecheck/unit/build/E2E |
| Dashboard | Рабочее пространство руководителя (`feat/claude/dashboard-improvements`) | Группы по важности (UI-пороги по score), поиск, фильтры по важности/источнику, preview письма, empty/loading/error states; без pagination; источник определяется через `GET /sources/{id}` (N запросов, Issue #4) |
| Интерфейс подключения интеграций | Реализован (!13, `main@a1e70f6`) | Connect/sync/revoke на mock E2E и локальном FastAPI; статус после connect — «Ожидает проверки»; backend-ограничения — Issues #1–#3 |
| GigaChat OAuth/provider | **Mock-tested, live не подтвержден** | Token cache/refresh, typed errors, strict JSON Schema; реальных вызовов не было |
| Structured AI workflow | Реализован и mock-tested | Idempotency, tenant binding, LIVE validation, budget; synthetic endpoint существует |
| Yandex IMAP adapter | **Mock-tested, live не подтвержден** | TLS/read-only/UID cursor/plain text; реальный mailbox не вызывался |
| Ручная Yandex sync API | Реализована на backend | Connect/sync/revoke; sync запускает AI для новых сообщений |
| Автоматическая Yandex sync | **Отсутствует** | Background loop очищает только expired sessions; Celery/scheduler/worker нет |
| Открытие исходного письма | **Частично** | Внутренний source detail, preview в карточке и AI-анализ при переходе с Dashboard; внешняя ссылка только для HTTPS; Yandex `source_url=None` — показывается пустое состояние |
| AI usage budget | Реализован | Per-owner minute/UTC day ledger, advisory lock, replay без нового вызова |
| Fernet credentials | Реализован | Ciphertext-only storage и revoke; integration tests + исторический restore drill |
| GitLab CI | Реализован | Backend unit/PostgreSQL, frontend lint/typecheck/unit/build, Playwright |
| Production Compose / Caddy / backups | Artifacts реализованы | Docker builds и config проверены; production restore не выполнялся в этом аудите |
| Offline deployment | Реализован в открытом !10 | Не входит в `main`; использование на VPS сообщено владельцем |
| Calendar / Telegram / Qdrant / AI chat / стенографист | Не реализованы | Следующие этапы после MVP; Redis/Qdrant в dev Compose не являются интеграцией |

## 4. Проверки этого аудита

Среда: Windows, Docker Desktop linux/amd64; Python venv 3.13.17; Node.js 24.12.0; npm 11.7.0; Docker Engine 29.10.1; Compose 5.8.1. CI/Docker baseline — Python 3.13 и Node 22.

| Проверка | Результат 07.12.2026 |
|---|---|
| `compileall`, `ruff check`, `ruff format --check` | PASS; 62 файла formatted |
| Backend unit без integration | **41 passed**, 1 Starlette deprecation warning |
| PostgreSQL 17 integration на одноразовом контейнере | **12 passed**, включая downgrade/upgrade |
| Итого backend | **53 passed** |
| ESLint + TypeScript | PASS |
| Vitest | **7 passed** в 4 test files |
| Vite/PWA production build | PASS, 6 precache entries |
| Playwright desktop/mobile против реального FastAPI + PostgreSQL + migrations + seed | **4 passed** |
| Backend Docker build | PASS, `copilot-api:team-bootstrap` |
| Frontend Docker build (Node 22 → Nginx) | PASS, `copilot-frontend:team-bootstrap` |
| Development Compose `config --quiet` с synthetic values | PASS |
| `pip check` | PASS |
| `npm audit` | **FAIL: 2 dev-dependency vulnerabilities — 1 low, 1 critical** |

`npm audit` показывает `cross-spawn` (critical, Windows batch/spawn advisories) и `minimatch` (low), обе с доступным fix через lockfile update. Это расхождение с историческим отчетом `0 vulnerabilities`; lockfile в документационном bootstrap не менялся.

Одноразовые PostgreSQL containers и API были остановлены/удалены. Live GigaChat, реальный IMAP и VPS не вызывались.

## 5. Внешний staging — только read-only проверка

07.12.2026 без авторизации и без изменений сервера:

- `GET https://mariandr.ru/` — PASS, отображается React «Вход в рабочее пространство»;
- `GET https://mariandr.ru/healthz` — PASS, `{"status":"ok"}`;
- `GET https://mariandr.ru/readyz` — PASS, `{"status":"ready","checks":{"application":"ok","database":"ok"}}`.

По предоставленному владельцем контексту ранее также подтверждены вход, Dashboard, PostgreSQL/migrations на VPS; в этом аудите они не повторялись, поскольку production credentials не запрашивались. Используются `/opt/copilot-staging/app`, `/etc/copilot-staging/.env.production`, memory override и локальный VPS override `GODEBUG=http2client=0` для Caddy. Последний override не находится в Git и здесь не проверялся.

## 6. Кодовые пробелы и риски для ближайших задач

1. Frontend вызывает `/integrations` и Yandex endpoints с !13 (07.12.2026); `/analysis/run` в UI не используется.
2. `YandexMailService.sync` всегда создает `SourceDetail(source_url=None)`; MVP «открыть исходное письмо» ограничен внутренней страницей.
3. Автоматической периодической синхронизации и durable retry queue нет.
4. Connect сохраняет credentials и возвращает `NOT_CONFIGURED`; фактическая IMAP auth происходит только при sync.
5. В `POST /integrations/yandex/sync` `GigaChatError`/`AnalysisWorkflowError` не входят в локальные catches; кроме AI budget, такие provider failures попадают в общий `500`, а не в согласованный `503` analysis workflow. Это видно по коду и требует regression test при исправлении.
6. Sync обрабатывает batch последовательно и фиксирует cursor только в конце; retry/partial failure semantics нужно укрепить до автоматического запуска.
7. Backend lockfile используется как constraints, но `pyproject.toml` допускает диапазоны; для воспроизводимости обязателен `-c backend/requirements.lock`.
8. Node 24 локально проверен, но поддерживаемый CI/Docker baseline остается Node 22.

## 7. Что остается неподтвержденным

- Реальные OAuth/completion GigaChat, поддержка выбранных model/scope/JSON Schema на конкретном аккаунте.
- Реальная Yandex app-password auth, mailbox formats, UID behavior и внешняя ссылка на письмо.
- Live UI vertical slice и автоматическое появление новых результатов.
- Текущий production backup/restore и live smoke — не запускались в этом аудите.
- Полное содержимое production env, локальный VPS override и состояние контейнеров — секреты/VPS не запрашивались и не изменялись.
