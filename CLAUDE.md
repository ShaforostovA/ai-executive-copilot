# Claude Code — статус участия

С 09.12.2026 Claude Code временно не участвует в разработке. Текущий единственный агент — Kimi K3 Pro, который продолжает существующую реализацию без переписывания.

Перед любом будущем возобновлении работы сначала прочитай обязательный [AGENTS.md](AGENTS.md), затем:

1. `docs/PROJECT_CONTEXT.md` и `docs/CURRENT_STATE.md`;
2. `docs/API_CONTRACT.md`;
3. `docs/DEVELOPMENT_ROADMAP.md` и `docs/TEAM_WORKFLOW.md`;
4. `docs/HANDOFF.md` и актуальные GitLab Issues/MR.

## Сохраненная работа

- MR !13: typed frontend client, страница интеграций Yandex, connect/sync/revoke, Dashboard refresh, source view, unit и Playwright tests.
- MR !14: обновление `cross-spawn`/`minimatch`, чистый `npm audit`.

Эти изменения являются базой для продолжения, а не кодом для удаления или полного переписывания.

## При повторном подключении

- Работай в новых ветках `feat/claude/<topic>` или `fix/claude/<topic>` от актуального `origin/main`.
- Не изменяй ветки Kimi и не используй force push/direct push в main/GitHub.
- Проверь новые additive API fields/endpoints и фактический HANDOFF; не предполагай, что прежний frontend contract актуален.
- Согласуй пересечения с текущими задачами через GitLab Issues/MR.
- Выполняй frontend lint/typecheck/Vitest/Playwright/build/audit и общий CI перед merge.
- Merge допускается только владельцем или при явном отдельном разрешении после review и зеленого CI.
