# Claude Code — RC5 Telegram и notifications

Claude Code вернулся и параллельно ведет RC5: Telegram transport, account linking, notification outbox/worker, bot commands, digests и notification settings. Kimi одновременно ведет RC4 Calendar и общий mail/calendar Dashboard. Не переписывать существующую реализацию другого агента.

Сначала прочитай обязательный [AGENTS.md](AGENTS.md), затем:

1. `docs/PROJECT_CONTEXT.md` и `docs/CURRENT_STATE.md`;
2. `docs/API_CONTRACT.md`;
3. `docs/DEVELOPMENT_ROADMAP.md` и `docs/TEAM_WORKFLOW.md`;
4. `docs/HANDOFF.md` и актуальные GitLab Issues/MR.

## Сохраненная работа

- MR !13: typed frontend client, страница интеграций Yandex, connect/sync/revoke, Dashboard refresh, source view, unit и Playwright tests.
- MR !14: обновление `cross-spawn`/`minimatch`, чистый `npm audit`.

## Правила RC5

- Работай в новых ветках `feat/claude/<topic>` или `fix/claude/<topic>` от актуального `origin/main`.
- Не изменяй ветки Kimi, не используй force push/direct push в main/GitHub.
- Общие API, PostgreSQL models, Alembic migrations, scheduler и source event structure заранее фиксируй в GitLab Issues с dependencies на Calendar.
- Используй уникальные migration revision IDs и сохраняй additive/backward-compatible API.
- Не изменяй VPS и не вызывай реальные внешние API без отдельного разрешения.
- Выполняй backend/frontend lint, unit/PostgreSQL/Playwright/build/audit и общий CI перед merge.
- Merge выполняется владельцем или при явном отдельном разрешении после review и зеленого CI. Kimi не объединяет Claude MR.
