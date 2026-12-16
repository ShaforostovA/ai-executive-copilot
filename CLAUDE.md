# Claude Code — сохраненная работа и правила возвращения

Сначала прочитай обязательный [AGENTS.md](AGENTS.md), затем `docs/CURRENT_STATE.md`, `docs/API_CONTRACT.md`, `docs/DEVELOPMENT_ROADMAP.md`, `docs/TEAM_WORKFLOW.md` и `docs/HANDOFF.md`.

## Текущий статус

Claude Code временно неактивен и не является блокирующей зависимостью проекта. Kimi — единственный активный full-stack AI-агент и отвечает за завершение всех модулей. Существующие коммиты, авторство, архитектура и результаты Claude сохраняются; работающие компоненты не переписываются без обоснованной необходимости.

RC4/RC5/RC6/RC7/RC8 объединены в `main` через MR !49 (`22738cc8198135f1ff6c4a0d615e2af58ffa4e27`). Исходные ветки не удалены. Redundant MR закрыты или автоматически отмечены merged со ссылкой на !49.

## Сохраненные зоны работы

- RC5: Telegram transport, account linking, notification outbox/worker, bot commands, digests, privacy/settings и frontend.
- RC8: TranscriptionProvider, mock/faster-whisper adapters, media pipeline, PostgreSQL queue/persistence, worker, minutes, backend API и meetings UI.
- Ранние MR !13/!14: Yandex frontend и dependency audit.

## При будущем возвращении

- Использовать новые ветки `feat/claude/<topic>` или `fix/claude/<topic>` от актуального `origin/main` после согласования задачи с владельцем.
- Не изменять ветки Kimi, не использовать force push/direct push в main/GitHub.
- Сохранять additive/backward-compatible API и координировать миграции через GitLab Issues.
- Не изменять VPS и не вызывать реальные внешние API без отдельного разрешения.
- Выполнять полный backend/frontend regression; режим LOCAL PASS / CI BLOCKED не выдавать за successful CI.
