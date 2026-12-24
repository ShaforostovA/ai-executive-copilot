# AI Executive Co-pilot

## Закрытый профиль LITE · 24.12.2026

Экспериментальная конфигурация для одного ядра и 1968 MiB. Совместимость с VPS ещё не подтверждена. [Запуск из PowerShell](docs/VPS_LITE_DEPLOYMENT.md) · [Результаты и ограничения](docs/CURRENT_STATE.md) · [Мастер](docs/INITIAL_SETUP.md) · [Права](docs/SYSTEM_SETTINGS.md) · [Модули](docs/FEATURE_MANAGEMENT.md) · [Метрики](docs/RESOURCE_MANAGEMENT.md) · [Провайдеры](docs/AI_PROVIDERS.md).

**21.12.2026 · локальное продолжение MR !50** — [профили LIVE и локальная речь](docs/LOCAL_LIVE.md), [проверенные сценарии и ограничения](docs/MVP_REQUIREMENTS_TRACEABILITY.md), [материалы для пилота](docs/PILOT_MEASUREMENTS.md). Для мобильного клиента используется адаптивная PWA.

**MR !50 · проверка MVP от 18.12.2026** — [Запуск LIVE без DEMO на Windows и Linux](docs/LOCAL_LIVE.md) · [Сценарии, доказательства и открытые вопросы](docs/MVP_REQUIREMENTS_TRACEABILITY.md). Итоговая offline-сборка ожидает визуальной приёмки.

B2B SaaS-ассистент руководителя. Основной репозиторий — **GitLab**, GitHub — автоматически обновляемое **read-only зеркало**.

> [v1.0.0-rc.1](docs/V1_RELEASE_CANDIDATE.md) · [Руководство пользователя](docs/USER_GUIDE.md) · [Запуск и установка](docs/ADMIN_GUIDE.md) · [Статус проверок](docs/CURRENT_STATE.md)

## Основной стек и границы

- Backend: Python 3.13, FastAPI (модульный монолит).
- PostgreSQL 17, SQLAlchemy 2, Alembic, server cookie-session auth.
- GigaChat OAuth/structured analysis и read-only Yandex IMAP — реализованы; фактический mock/live статус зафиксирован в CURRENT_STATE.
- Frontend: React + TypeScript + Vite/PWA.
- Dev-окружение: Docker Compose. CI/E2E: GitLab CI, Vitest и Playwright.
- Local candidate: Qdrant semantic memory, Telegram mock, AI-чат и стенографист; production external services по умолчанию выключены.

## Первый локальный запуск

Быстрый demo Windows с mock providers и persistent PostgreSQL:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1
```

Откройте `http://127.0.0.1:5173`. Synthetic login и остановка: [LOCAL_DEMO](docs/LOCAL_DEMO.md).

Ручной development запуск:

1. Прочитайте [AGENTS.md](AGENTS.md) и [TEAM_WORKFLOW](docs/TEAM_WORKFLOW.md).
2. Скопируйте `.env.example` в `.env` и задайте независимый локальный PostgreSQL password и synthetic seed password (не production secrets).
3. Запустите `docker compose -f infra/compose.dev.yml --env-file .env up --build -d`.
4. Проверьте `http://127.0.0.1:8000/healthz` и `/readyz`.
5. Создайте synthetic login по [Phase 3](docs/PHASE3_POSTGRES_AUTH.md).
6. Запустите `npm.cmd ci --prefix frontend` и `npm.cmd run dev --prefix frontend`; откройте `http://127.0.0.1:5173`.
7. Остановите контейнеры: `docker compose -f infra/compose.dev.yml --env-file .env down` без `-v` для сохранения dev data.

Backend venv на Windows:

```bash
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -e './backend[dev]' -c backend/requirements.lock
backend/.venv/Scripts/python.exe -m pytest -q backend/tests --ignore=backend/tests/integration
```

Полные integration/E2E команды и правила одноразовой БД находятся в [TEAM_WORKFLOW](docs/TEAM_WORKFLOW.md).

## Как работать в команде

- Только GitLab: все `push`, Issues, Merge Requests и CI — там.
- `main` — защищенная ветка; без прямых push и force push.
- Kimi — единственный активный full-stack агент: `feat/kimi/<topic>`, `fix/kimi/<topic>`, `integration/kimi/<topic>`.
- Claude Code временно неактивен; его коммиты и реализации сохраняются без переписывания истории.
- API изменяется только после согласования по [API_CONTRACT](docs/API_CONTRACT.md).
- Merge Request содержит задачу, проверки и ограничения; merge контролирует владелец.
- Не записывайте в репозиторий ключи API, пользовательские данные, cookies, sessions, `.env`, логи и дампы.
- Production VPS и реальные платные/mailbox API требуют отдельного явного разрешения.

## Структура

```text
backend/                    FastAPI, PostgreSQL, auth, GigaChat и AI workflow
frontend/                   React/TS/Vite/PWA Dashboard и Playwright E2E
bot/                        будущие Telegram-обработчики
infra/                      Docker Compose, Caddy, backup/restore и release scripts
docs/                       контекст, API, состояние, roadmap, runbook и ADR
.gitlab-ci.yml              backend/PostgreSQL/frontend lint, tests, build и E2E
.env.example                образец только локальных настроек
```

## Документация для нового агента

Начинать здесь:

- [Обязательные общие инструкции](AGENTS.md)
- [Claude Code](CLAUDE.md)
- [Продукт и архитектура](docs/PROJECT_CONTEXT.md)
- [Фактическое состояние и проверки](docs/CURRENT_STATE.md)
- [Точный API contract](docs/API_CONTRACT.md)
- [Roadmap и независимые задачи](docs/DEVELOPMENT_ROADMAP.md)
- [Совместная разработка и локальный запуск](docs/TEAM_WORKFLOW.md)
- [Последний handoff](docs/HANDOFF.md)

История и эксплуатация:

- [Offline staging deployment и перенос Docker images](docs/OFFLINE_DEPLOYMENT.md)
- [Public MVP safeguards и Яндекс Почта](docs/PHASE5_PUBLIC_MVP.md)
- [React и AI workflow](docs/PHASE4_REACT_AI_WORKFLOW.md)
- [PostgreSQL и серверная авторизация](docs/PHASE3_POSTGRES_AUTH.md)
- [GigaChatProvider](docs/GIGACHAT_PROVIDER.md)
- [Staging deployment](docs/STAGING_DEPLOYMENT.md)
- [Фактический анализ VPS и memory profile](docs/VPS_ANALYSIS.md)
- [v1 release notes и acceptance protocol](docs/V1_RELEASE_CANDIDATE.md)
- [Release readiness](docs/RELEASE_READINESS.md)
- [Руководство пользователя](docs/USER_GUIDE.md)
- [Руководство администратора](docs/ADMIN_GUIDE.md)
- [Production resource profiles](docs/PRODUCTION_PROFILES.md)
- [Production deploy, backup и rollback](docs/PRODUCTION_RUNBOOK.md)
- [Live acceptance testing](docs/LIVE_ACCEPTANCE_TESTING.md)
- [Live integration smoke после разрешения](docs/LIVE_INTEGRATION_SMOKE.md)
- [Порядок разработки](docs/CONTRIBUTING.md)
- [Зеркалирование](docs/MIRRORING.md)
- [Решения](docs/DECISIONS.md)

**Важно:** репозиторий не содержит учетных данных. Live GigaChat, реальная почта и production deploy выполняются только после отдельного разрешения владельца.
