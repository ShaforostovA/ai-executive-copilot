# Handoff — переход к командной разработке

Дата: 07.12.2026.

Ветка: `feat/kimi/team-bootstrap`.

База: `origin/main@59ea315e33b469693dddf9d604b8f575d61f1caf` (`v0.1.0-rc2`).

## 1. Что сделано в этой сессии

- Выполнен `git fetch --all --prune --tags`; проверены `main`, tags, все MR через GitLab API и pipelines.
- Подтверждено: MR !1–!9 merged; !10 opened/mergeable на `9b3319d`; более новых изменений нет.
- Изучены backend/frontend код, Pydantic/TypeScript contracts, SQLAlchemy models/Alembic, workflows, tests, CI, Compose и существующая документация.
- Создано окружение Python 3.13.17 в `backend/.venv`, установлены dependencies с `requirements.lock`; frontend установлен через `npm ci`.
- Выполнены unit, реальные PostgreSQL integration и browser E2E; собраны оба Docker images.
- Выполнены только read-only HTTPS checks staging root/health/readiness.
- Подготовлены `AGENTS.md`, `CLAUDE.md`, project/current/API/roadmap/team/handoff documents.
- Функциональный код, dependencies lockfiles, production и внешние live API не изменялись.

## 2. Фактические результаты проверок

| Область | Результат |
|---|---|
| Backend compile/Ruff/format | PASS |
| Backend unit | 41 passed |
| PostgreSQL 17 integration | 12 passed |
| Frontend lint/typecheck | PASS |
| Frontend Vitest | 7 passed |
| Frontend Vite/PWA build | PASS |
| Playwright desktop/mobile | 4 passed |
| Backend/frontend Docker builds | PASS |
| Development Compose config | PASS |
| `pip check` | PASS |
| `npm audit` | 2 vulnerabilities: 1 low (`minimatch`), 1 critical (`cross-spawn`) |
| `https://mariandr.ru/` | React login отображается |
| `https://mariandr.ru/healthz` | `status=ok` |
| `https://mariandr.ru/readyz` | `status=ready`, `database=ok` |

Временные контейнеры PostgreSQL удалены, локальный API остановлен. Один известный Starlette TestClient deprecation warning не влияет на результат.

## 3. Что не выполнялось

- Не было GigaChat OAuth/completion, платных запросов или реальных credentials.
- Не было подключения к Yandex mailbox или чтения реальных писем.
- Не было SSH/VPS actions, production login, migrations, backup/restore, deploy или изменений DNS/firewall.
- Не было push в GitHub, прямого push в `main`, force push или merge.
- Не повторялся historical release backup/restore drill; его прошлый PASS относится к release smoke !7, а не к этой сессии.

## 4. Главные выводы

- Backend endpoints Yandex connect/sync/revoke существуют, но frontend ими еще не пользуется.
- Автоматической синхронизации нет; текущий maintenance loop очищает только expired sessions.
- Yandex source содержит внутренний текст, но `source_url=null`; внешняя ссылка на письмо не реализована.
- GigaChat и Yandex подтверждены только mocks/tests, не live.
- Connect не проверяет IMAP credentials до sync.
- Sync router не маппит `GigaChatError`/`AnalysisWorkflowError` в 503; они получают общий 500. Нужны regression tests и исправление отдельной backend-задачей.
- `npm audit` больше не соответствует историческому `0 vulnerabilities`; требуется отдельный dependency maintenance MR.

Точное состояние — `docs/CURRENT_STATE.md`, точный контракт — `docs/API_CONTRACT.md`.

## 5. Следующие независимые шаги

### Kimi

1. **K1/K2:** Yandex sync error mapping + batch/cursor retry safety без изменения response shape.
2. **K3:** безопасная ссылка на исходное письмо через существующий `source_url`.
3. После ручного vertical slice — scheduler/automatic sync с overlap/budget/restart tests.
4. Live smoke только после отдельного разрешения владельца.

### Claude Code

1. **C1:** typed API client/types для integrations и Yandex согласно API_CONTRACT.
2. **C2/C3:** форма connect, sync/revoke, sync counters, refresh Dashboard и error states.
3. **C4/C5:** source external-link states и Playwright mock vertical flow desktop/mobile.
4. Не ожидать email аккаунта/folder/progress/new analyses в ответах, которых нет.

### Один владелец dependency task

Согласовать K5/C6: обновить `cross-spawn` и `minimatch` через lockfile, затем повторить audit + полный frontend suite. Не дублировать lockfile edits в двух ветках.

Подробные acceptance criteria и зависимости — `docs/DEVELOPMENT_ROADMAP.md`.

## 6. Блокеры и внешние решения

- Merge bootstrap и !10 контролирует владелец; auto-merge не использовать.
- Live GigaChat/Yandex и любые действия на VPS требуют отдельного явного разрешения.
- Для live acceptance нужны технические аккаунты/app password и согласованный budget; секреты не переносить в Git/chat.
- Для scheduler нужно согласовать resource budget VPS 4 GB до добавления нового долгоживущего service.

## 7. Как продолжить новому агенту

1. Прочитать `AGENTS.md` и документы из его раздела «Начало каждой задачи».
2. Выполнить fetch, проверить merge bootstrap/!10 и актуальный `origin/main` — не предполагать, что этот HANDOFF новее Git.
3. Выбрать задачу своей зоны из roadmap, создать собственную feature-ветку.
4. Не менять API без предварительного согласования; не выдавать mock за live.
5. После задачи обновить CURRENT_STATE/HANDOFF с commit, MR и фактическими проверками.

## 8. Bootstrap MR

Создан [MR !11 — docs: bootstrap parallel team development](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/merge_requests/11) из `feat/kimi/team-bootstrap` в `main`.

Первый documentation commit: `a4ead87`. MR содержит результаты проверок и предупреждение `npm audit`. Auto-merge и самостоятельный merge не выполняются; решение остается за владельцем проекта.

## 9. Frontend — Claude Code (07.12.2026)

**Проверено локально / mock-tested**, live API и VPS не использовались.

- !13 `feat/claude/yandex-integration-ui` и !14 `fix/claude/frontend-audit-deps` объединены в `main@a1e70f6`, pipelines success. Повторно на дереве `main`: npm audit 0, Vitest 63, build, Playwright 10, backend unit 49.
- Backend-задачи по жизненному циклу интеграций переданы Kimi: Issues #1–#3. Frontend их не дублирует; после изменения `IntegrationStatus` нужен только fallback-апдейт UI.
- `feat/claude/dashboard-improvements`: Dashboard как рабочее пространство — группы по важности (UI-пороги 80/60/40 по `score`, backend их не задает), поиск по AI-полям и загруженному тексту писем, фильтры по важности и `source_type`, состояние фильтров в URL, preview письма в карточке, AI-анализ на странице источника (из router state, без новых запросов), skeleton/empty/no-results/error states, mobile.
- Ограничение: `AttentionItem` не содержит типа источника, поэтому UI загружает `GET /sources/{id}` для первых 200 событий (4 параллельных запроса, кэш в памяти до logout). Предложено additive-поле — Issue #4.
- Следующий независимый шаг frontend: обработка нового поля `IntegrationStatus` после решения по Issue #2; polling Dashboard — только после этапа 2 (автоматический sync).
