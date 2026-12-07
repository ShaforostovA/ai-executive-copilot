# Как вносить изменения

Сначала прочитайте `AGENTS.md` и `docs/TEAM_WORKFLOW.md`; они содержат актуальные обязательные правила для Kimi и Claude Code.

1. Проверьте задачу и критерии приемки в GitLab Issue/roadmap.
2. Обновите `origin/main` и создайте собственную ветку:
   - `feat/kimi/<topic>` / `fix/kimi/<topic>`;
   - `feat/claude/<topic>` / `fix/claude/<topic>`.
3. Делайте небольшие коммиты; не включайте персональные данные, токены, `.env`, lockfile changes вне задачи и generated artifacts.
4. API-изменения заранее согласуйте со вторым разработчиком и обновите `docs/API_CONTRACT.md`, типы и тесты.
5. Выполните проверки из `docs/TEAM_WORKFLOW.md` на итоговом diff.
6. Отправьте только свою feature-ветку в GitLab и создайте Merge Request → `main`.
7. Дождитесь содержательного review и зеленого pipeline. Merge контролирует владелец проекта; auto-merge самостоятельно не включать.
8. После merge GitLab обновляет GitHub push mirror. Прямой push в GitHub запрещен.

## Правила MR

- Не объединять при красном CI и не скрывать warnings/audit failures.
- Описать цель, фактические изменения, API compatibility, команды и результаты проверок, ограничения.
- Отдельно указать, что live API/VPS не вызывались, либо сослаться на явное разрешение и безопасный протокол.
- Не смешивать feature, dependency remediation и deployment без необходимости.
- Обновить `docs/HANDOFF.md` и, при изменении готовности, `docs/CURRENT_STATE.md`.

## Политика веток

- `main`: protected; прямые push запрещены.
- `feat/kimi/*`, `fix/kimi/*`: backend/integrations/DB/infra задачи Kimi.
- `feat/claude/*`, `fix/claude/*`: frontend/UI/E2E задачи Claude Code.
- Чужие ветки не изменять. Опубликованную ветку не перезаписывать force push/rebase; синхронизацию с main выполнять обычным merge.
- Ветки удаляются после merge владельцем.

## Именование коммитов

- `feat: add Yandex connection form`
- `fix: preserve mailbox cursor after provider failure`
- `docs: update actual API contract`
- `chore: refresh frontend dependency lockfile`
