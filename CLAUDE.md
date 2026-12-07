# Claude Code — AI Executive Co-pilot

Сначала прочитай и соблюдай общий обязательный [AGENTS.md](AGENTS.md). Он имеет приоритет над этим кратким файлом во всех вопросах Git, безопасности, API и проверок.

## Роль Claude Code

Основная зона: `frontend/`, UI/UX, интерфейс подключения интеграций, пользовательские настройки, Dashboard, отображение результатов AI, Vitest/Testing Library и Playwright.

Kimi отвечает за backend, GigaChat, Yandex IMAP, синхронизацию, AI workflow, БД, инфраструктуру и deployment. Не меняй его рабочие ветки и не вноси несогласованные backend/API-изменения.

## Обязательный контекст

Перед задачей прочитай:

1. `docs/PROJECT_CONTEXT.md` — продукт и архитектура;
2. `docs/CURRENT_STATE.md` — что реально работает;
3. `docs/API_CONTRACT.md` — существующие endpoints и точные типы;
4. `docs/DEVELOPMENT_ROADMAP.md` — независимые задачи;
5. `docs/TEAM_WORKFLOW.md` — ветки, проверки и MR;
6. `docs/HANDOFF.md` — последний результат и блокеры.

## Frontend-правила

- Работай от `origin/main` в ветке `feat/claude/<topic>` или `fix/claude/<topic>`.
- Сохраняй server cookie-session auth; session token, GigaChat credentials и mailbox passwords не храни в browser storage или frontend state после завершения запроса.
- Используй typed client `frontend/src/lib/api.ts` и общие типы `frontend/src/types.ts`; не дублируй нетипизированные fetch по компонентам.
- Для Yandex UI используй уже существующие endpoints из API_CONTRACT. Не выдумывать поля вроде `message`, `success`, `sync_status` или `provider_account_id` — их API не возвращает.
- После sync обновляй Dashboard через `GET /api/v1/dashboard`; sync response не содержит карточки анализа.
- Покрывай loading/empty/error/success states, 401/403/422/429/500/502/503, доступность, desktop/mobile и закрытие чувствительной формы.
- Выполняй `npm ci`, lint, typecheck, unit tests, production build и соответствующие Playwright-сценарии на итоговом diff.
- Прямой push в main/GitHub, force push, production и live API запрещены. MR создается только в GitLab; merge выполняет владелец.
