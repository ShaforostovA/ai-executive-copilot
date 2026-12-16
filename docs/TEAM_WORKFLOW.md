# Рабочий процесс разработки

Актуализировано: 16.12.2026. Kimi — единственный активный full-stack AI-агент и отвечает за все модули. Claude Code временно неактивен; его реализации, авторство и история сохраняются и не являются блокирующей зависимостью. Общие API/DB/scheduler изменения фиксируются через GitLab Issues. Обязательные правила — `AGENTS.md`. VPS deployment и live API требуют отдельного разрешения.

## 1. Репозитории и разрешения

- Основной GitLab: https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot
- GitHub read-only mirror: https://github.com/ShaforostovA/ai-executive-copilot
- Staging: https://mariandr.ru

Все push, Issues, MR и CI — только GitLab. Прямой push в GitHub/main, force push и изменение чужих веток запрещены. Merge допускается владельцем или в пределах его явного письменного разрешения после self-review и зеленого CI. Production VPS и платные/live API требуют отдельного разрешения владельца.

## 2. Ветки

- Kimi: `feat/kimi/<topic>`, `fix/kimi/<topic>` — все текущие модули.
- При будущем возвращении Claude: `feat/claude/<topic>`, `fix/claude/<topic>` — по согласованной зоне задачи.

Начало задачи:

```bash
git status --short --branch
git fetch origin --prune --tags
git switch main
git merge --ff-only origin/main
git switch -c feat/kimi/<topic>   # или feat/claude/<topic>
```

Если `main` обновился во время работы, не делать force push/rebase опубликованной ветки. Перенести новые commits через обычный merge `origin/main` в feature-ветку, разрешить только свои конфликты и повторить проверки.

Не редактировать `origin/feat/offline-staging-release` (!10) или ветки второго разработчика. Для связанной работы создать свою ветку от согласованной базы и явно указать dependency в MR.

## 3. Координация изменений

- Backend и frontend развиваются на основе зафиксированного `docs/API_CONTRACT.md` и существующей реализации Claude/Kimi.
- Новые fields/endpoints сначала оформлять в GitLab Issue: мотивация, exact JSON, statuses/errors, backward compatibility и миграция клиента. При возвращении Claude уведомление направляется там же.
- Изменения `frontend/package-lock.json` имеет один владелец в задаче, чтобы избежать конфликтов и не связанных обновлений.
- `CURRENT_STATE.md`, `API_CONTRACT.md`, `HANDOFF.md` и `DEVELOPMENT_ROADMAP.md` обновлять после каждого этапа; перед push синхронизироваться с `origin/main` обычным merge.
- Не смешивать независимые крупные features, dependency remediation и deployment changes в одном MR.

## 4. Commit и Merge Request

1. Проверить `git diff --check`, состав diff и отсутствие секретов/generated artifacts.
2. Сделать небольшой conventional commit, например `docs: bootstrap team workflow` или `feat: add Yandex connection form`.
3. `git push -u origin <branch>` — разрешено для собственной feature-ветки.
4. Создать MR → `main`; auto-merge только при явном разрешении владельца.
5. В MR указать: цель, фактические изменения, API compatibility, команды/результаты тестов, ограничения, отсутствие live/VPS действий и следующий шаг.
6. Выполнить self-review и зеленый pipeline. Merge выполняет владелец или Kimi только в пределах явного письменного разрешения: задача выполнена, конфликтов/секретов/критических регрессий нет, обязательный CI зеленый. Отдельный режим LOCAL PASS / CI BLOCKED допускается только по прямому решению владельца с фиксацией точного SHA и локальных результатов, без имитации successful CI.

## 5. Воспроизводимое окружение

### Требования

- Git, Docker Desktop/Engine с Compose;
- Python 3.13 (`pyproject.toml`: `>=3.13,<3.14`);
- Node.js 22 как CI/Docker baseline; Node 24.12.0 также проверен 07.12.2026;
- Windows PowerShell: использовать `npm.cmd`/`npx.cmd` и прямой путь к Python venv при ExecutionPolicy restrictions.

### Backend

Из корня репозитория:

```bash
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install --disable-pip-version-check \
  -e './backend[dev]' -c backend/requirements.lock
backend/.venv/Scripts/python.exe -m pip check
```

На Linux/macOS аналог: `python3.13 -m venv backend/.venv`, затем `backend/.venv/bin/python`.

Системная команда `python` может указывать на неподдерживаемую версию; проверять `backend/.venv/.../python --version`, а не полагаться на PATH.

### Frontend

```bash
npm.cmd ci --prefix frontend
```

Использовать только committed `package-lock.json`; не выполнять `npm audit fix` в чужом feature MR.

### Быстрый local demo Windows

Готовый launcher: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1`. URL `http://127.0.0.1:5173`, synthetic login и остановка описаны в `docs/LOCAL_DEMO.md`. Используются только mock providers; PostgreSQL volume сохраняется.

### Development services

Скопировать `.env.example` в локальный `.env`, задать независимый random local PostgreSQL password в обоих местах URL и `COPILOT_DEMO_SEED_PASSWORD` длиной минимум 12 символов. Не использовать реальные integration credentials.

```bash
docker compose -f infra/compose.dev.yml --env-file .env up --build -d postgres
# Dev API применяет Alembic при собственном запуске:
docker compose -f infra/compose.dev.yml --env-file .env up --build -d api
```

Seed на хосте требует URL `127.0.0.1:5432` из `.env`:

```bash
backend/.venv/Scripts/python.exe backend/scripts/seed_demo_data.py
npm.cmd run dev --prefix frontend
```

Открыть `http://127.0.0.1:5173`; synthetic organization — `demo`, email — `demo@example.test`, пароль — только локально заданный seed password. Остановка: `docker compose -f infra/compose.dev.yml --env-file .env down` без `-v` для сохранения dev data.

## 6. Обязательные проверки

### Backend lint/unit

```bash
backend/.venv/Scripts/python.exe -m compileall -q backend/src backend/tests
backend/.venv/Scripts/python.exe -m ruff check backend
backend/.venv/Scripts/python.exe -m ruff format --check backend
backend/.venv/Scripts/python.exe -m pytest -q backend/tests --ignore=backend/tests/integration
```

### PostgreSQL integration

Использовать отдельный одноразовый PostgreSQL 17, не dev/production DB. Пример с synthetic password и отдельным port:

```bash
docker run --rm -d --name copilot-integration \
  -e POSTGRES_USER=copilot_test -e POSTGRES_DB=copilot_test \
  -e POSTGRES_PASSWORD=ci_postgres_only \
  -p 127.0.0.1:55432:5432 postgres:17-alpine
# Дождаться pg_isready, затем:
COPILOT_TEST_DATABASE_URL='postgresql+asyncpg://copilot_test:ci_postgres_only@127.0.0.1:55432/copilot_test' backend/.venv/Scripts/python.exe -m pytest -q backend/tests/integration # gitleaks:allow
docker rm -f copilot-integration
```

Fixture сам выполняет `downgrade base` и `upgrade head` только в указанной test DB. Не направлять `COPILOT_TEST_DATABASE_URL` на окружение с нужными данными.

### Frontend

```bash
npm.cmd run lint --prefix frontend
npm.cmd run typecheck --prefix frontend
npm.cmd test --prefix frontend
npm.cmd run build --prefix frontend
npm.cmd audit --prefix frontend
```

Audit failure нельзя скрывать; dependency fix выполнять отдельной согласованной задачей.

### Browser E2E

Необходимы PostgreSQL 17, migrations, FastAPI на `127.0.0.1:8000`, synthetic seed и `E2E_DEMO_PASSWORD`, совпадающий с локальным seed. GigaChat остается disabled.

```bash
npx.cmd --prefix frontend playwright install chromium
E2E_DEMO_PASSWORD='<local-synthetic-seed-password>' npm.cmd run test:e2e --prefix frontend
```

Playwright сам запускает Vite на `127.0.0.1:5173`. Использовать только synthetic DB и technical test data; после проверки остановить API и одноразовую БД.

### Docker/config перед infra или release changes

```bash
docker build --file backend/Dockerfile --tag copilot-api:local-check .
docker build --file frontend/Dockerfile --tag copilot-frontend:local-check .
POSTGRES_USER=copilot POSTGRES_DB=copilot POSTGRES_PASSWORD=local_only \
  docker compose -f infra/compose.dev.yml config --quiet
```

Production Compose и VPS memory override проверять с фиктивными env values локально; не подключаться к VPS.

## 7. Definition of Done и handoff

- Изменение покрыто соответствующими unit/integration/browser tests.
- Все проверки выполнены на финальном diff; warning/audit failures явно перечислены.
- API_CONTRACT и типы синхронизированы, если контракт согласованно изменился.
- CURRENT_STATE/HANDOFF не содержат неподтвержденных утверждений.
- `git status` показывает только предназначенные файлы; temporary containers/processes остановлены.
- Создан GitLab MR; ссылка, commit, результаты и блокеры добавлены в HANDOFF/MR.
