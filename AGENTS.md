# Обязательные инструкции для AI-разработчиков

Kimi является единственным активным AI-агентом и отвечает за все backend/frontend/integration/CI/CD задачи, включая ранее выделенные Claude RC5/RC8 модули. Claude Code временно неактивен и не является блокирующей зависимостью. Существующие коммиты, авторство и реализации Claude сохраняются; работающие компоненты не переписываются без необходимости. Общие API, PostgreSQL models, Alembic и scheduler dependencies фиксируются в GitLab Issues. Работа ведется в собственных ветках без force push.

## 1. Начало каждой задачи

1. Прочитать `docs/PROJECT_CONTEXT.md`, `docs/CURRENT_STATE.md`, `docs/API_CONTRACT.md`, `docs/DEVELOPMENT_ROADMAP.md`, `docs/TEAM_WORKFLOW.md` и `docs/HANDOFF.md`.
2. Проверить `git status --short --branch`; не удалять и не перезаписывать чужие незакоммиченные изменения.
3. Выполнить `git fetch origin --prune --tags`, проверить актуальные MR/issues и ответвиться от `origin/main`.
4. Код, миграции, OpenAPI и воспроизводимые проверки важнее старых отчетов и чатов.
5. Не повторять уже выполненные задачи и не переписывать работающую реализацию Claude/Kimi без архитектурной необходимости.

## 2. Ответственность и совместимость

- Kimi отвечает за всю архитектуру, backend, frontend, RC4/RC5/RC6/RC7/RC8, integration и CI/CD.
- Сохранять существующую реализацию Claude и историю; изменять её по необходимости для завершения продукта. При будущем возвращении Claude используются `feat/claude/*`/`fix/claude/*` по согласованию с владельцем.
- Не изменять чужие рабочие ветки без явного задания владельца. Migration revision IDs должны быть уникальными.
- Независимые крупные функции оформлять отдельными MR, не объединять весь MVP в один diff.
- Merge выполняется владельцем или агентом только в пределах явного письменного разрешения: соответствие задаче, self-review, нет конфликтов/секретов/критических регрессий и обязательный CI зеленый. Если владелец отдельно вводит режим LOCAL PASS / CI BLOCKED, фиксировать точный SHA, локальные проверки и не выдавать заблокированный pipeline за успешный CI.

## 3. Строгие запреты

- Не выполнять force push, прямой push в `main` и любой прямой push в GitHub.
- Не публиковать `.env`, production secrets, токены, пароли, cookies, session keys, личные письма, дампы БД или приватную диагностику.
- Не извлекать и не выводить OAuth credentials из keyring. GitLab operations выполнять через авторизованный `glab`.
- Не изменять VPS/DNS/firewall/production data без отдельного явного разрешения владельца.
- Не вызывать реальные платные GigaChat API или реальные почтовые ящики без отдельного разрешения. Mock HTTP/IMAP — стандарт разработки и CI.
- Не отключать TLS certificate validation, не включать live AI скрытно и не выдавать DEMO/mock за LIVE.
- Не обходить GitLab checks и не включать auto-merge без разрешения владельца.

GitLab — единственный upstream: `https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot`. GitHub — только автоматическое зеркало.

## 4. API и архитектура

1. Фактический контракт — `docs/API_CONTRACT.md`; реализация — FastAPI schemas/routers и frontend typed client/types.
2. Новые fields/endpoints сначала зафиксировать в соответствующем GitLab Issue и уведомить заинтересованных разработчиков.
3. Сохранять backward compatibility: additive response fields, новые endpoints и fallback для enum values предпочтительны. Несовместимые изменения требуют решения владельца.
4. Tenant/owner принимаются только из server session, не из доверенного browser payload.
5. После согласованного изменения обновить schemas/types/tests/API_CONTRACT/HANDOFF.
6. Scheduler, новые workers, Redis/Celery/Qdrant и другие инфраструктурные компоненты не добавлять без зафиксированного архитектурного решения и обоснования ресурсов VPS.

## 5. Обязательные проверки

- Backend: Python `>=3.13,<3.14`, `-c backend/requirements.lock`; unit, PostgreSQL integration, Ruff, format, compileall, pip check.
- Frontend: committed lockfile, `npm ci`; ESLint, TypeScript, Vitest, Playwright desktop/mobile, production build, npm audit.
- Инфраструктура: Docker builds, Compose validation, migrations и GitLab CI по затронутой области.
- Не заменять PostgreSQL tests SQLite, browser E2E компонентными tests, а mock integrations — live acceptance.
- Не менять tests формально ради green status и не скрывать warnings/audit failures.
- Перед merge выполнить self-review итогового diff, проверить `git status` и остановить временные processes/containers.

## 6. Документация и handoff

- После каждого этапа обновлять `docs/CURRENT_STATE.md`, `docs/HANDOFF.md`, `docs/DEVELOPMENT_ROADMAP.md`, а при API changes — `docs/API_CONTRACT.md`.
- Фиксировать MR/commit SHA, фактические tests, архитектурные решения, блокеры и следующую задачу.
- Разделять **mock-tested**, **проверено локально**, **read-only external check**, **live confirmed** и **не проверено**.
- Исторические PHASE/runbook сохранять; устаревшие статусы снабжать ссылкой на CURRENT_STATE, а не переписывать историю.
- Не включать реальные письма, приватные AI responses, secrets или production output в документацию/MR.
