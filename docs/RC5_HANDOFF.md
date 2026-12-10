# RC5 Handoff — Telegram и уведомления (Claude Code)

Обновляется после каждого этапа. Общий `docs/HANDOFF.md` не переписывается (его ведет Kimi).

База: `origin/main@7cfb782` (после `v0.1.0-rc3` и local demo RC4). Ветки stacked: каждая следующая основана на предыдущей.

## Этапы

| # | Ветка | Статус | Commit | MR |
|---|---|---|---|---|
| 1 | `feat/claude/rc5-telegram-architecture` | готово: ADR, API contract | см. git log | — |

## Окружение проверок

Linux, Python 3.13 venv с `requirements.lock`, Node 22. PostgreSQL 16 локально: Docker Hub недоступен из среды разработки Claude, поэтому PostgreSQL 17 container и Docker builds не запускались здесь. GitLab CI: **CI BLOCKED** (исчерпана квота shared runners, self-hosted runner настраивает Kimi).
