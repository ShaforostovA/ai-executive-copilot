# Handoff — параллельная функциональная разработка

Дата актуализации: 08.12.2026.

База: `origin/main@a1e70f6f124861bd70919e1145729d361f32953e`.

Документационная ветка: `feat/kimi/yandex-reliability-handoff`.

Первоначальный team bootstrap handoff сохранен в истории MR !11. Этот документ фиксирует состояние после merge !10–!14.

## 1. Статусы MR

- **!10 merged** — offline staging deployment, merge commit `6890385019ec886e4da3154e42e794de8ed52043`, pipeline success.
- **!11 merged** — общая командная документация; ветка синхронизирована с !10 обычным merge, конфликты README/runbook разрешены с сохранением обоих изменений. Merge commit `16e6d23bdd50535f351437ca76c1077b01369b46`, pipeline success.
- **!12 merged** — Yandex sync reliability после дополнительного review. Merge commit `9a949d2cd6d9cdc0f493647e4b9866a011238a40`, pipeline success.
- **!13 merged** — frontend Yandex integration UI от Claude Code. Merge commit `4e17efbde0a5f027d848a4e12e32928c520d9858`, pipeline success.
- **!14 merged** — frontend dependency remediation. Merge commit `a1e70f6f124861bd70919e1145729d361f32953e`, pipeline success.

Force push, direct push в `main`/GitHub и merge вне разрешенных !10–!12 от Kimi не выполнялись. Новый релиз не создавался.

## 2. Что реализовано и проверено

### Backend reliability

- Согласованные HTTP-коды GigaChat/IMAP/AI budget; `docs/API_CONTRACT.md` обновлен без изменения API shapes.
- Per-message contiguous cursor и безопасный partial retry.
- Идемпотентность source/analysis и отсутствие повторного AI call для сохраненного результата.
- PostgreSQL advisory lock на organization/owner/provider; concurrent sync не расходует budget повторно.
- `pg_try_advisory_xact_lock` polling освобождает DB connection между попытками; exception/cancellation безопасны.
- Tests подтверждают работу при `pool_size=2`, cancellation, provider outage и сбое записи после ответа provider.
- AI calls — at-least-once; retry после потери сохранения ответа снова вызывает provider и корректно списывает новую фактическую попытку.

### Frontend и dependencies

- Страница интеграций: connect/update password/sync/revoke, counters и Dashboard refresh.
- Обработка session/CSRF/validation/IMAP/AI errors и отсутствие password в browser storage.
- HTTPS-only external links; для Yandex `source_url=null` отображается понятное empty state.
- `cross-spawn` и `minimatch` обновлены; audit чистый.

### Финальные проверки merged `main`

| Область | Результат |
|---|---|
| Backend unit | 49 passed |
| PostgreSQL 17 integration | 17 passed |
| **Backend всего** | **66 passed** |
| Frontend Vitest | 63 passed / 9 files |
| Playwright desktop/mobile | 10 passed |
| Ruff/format/compileall/ESLint/TypeScript | PASS |
| Backend/frontend Vite и Docker builds | PASS |
| `pip check` | PASS |
| `npm audit` | 0 vulnerabilities |
| Pipelines !10–!14 | success |

## 3. Что не выполнялось

- Реальные GigaChat OAuth/completion и платные запросы.
- Подключение к реальному Yandex mailbox и чтение писем.
- Scheduler/automatic synchronization.
- Deployment текущего `main`, SSH/VPS, production migrations, backup/restore или DNS/firewall changes.
- Новый release/tag, direct GitHub push и force push.

## 4. Оставшиеся задачи

1. **#1:** очистить устаревшие `detail`/`last_sync_at` при повторном Yandex connect.
2. **#2:** сделать состояние подключения различимым и фиксировать sync failures в статусе.
3. **#3:** определить безопасную проверку mailbox credentials без включенного LIVE AI.
4. **#4:** отдельно согласовать API proposal для source type/title без N+1; не менять контракт вне согласования.
5. **K3:** Yandex deep link только после документированного identifier mapping или проверки на техническом mailbox; пока `source_url=null`.
6. **Scheduler:** отдельный MR после manual acceptance, с overlap protection, retry/restart tests и проверкой resource budget VPS.
7. **Live acceptance:** только после отдельного разрешения владельца, на технических аккаунтах и с минимальным budget.

Подробности — `docs/CURRENT_STATE.md`, `docs/API_CONTRACT.md`, `docs/DEVELOPMENT_ROADMAP.md`.

## 5. Как продолжить новому агенту

1. Прочитать `AGENTS.md` и обязательные документы из его первого раздела.
2. Выполнить fetch и проверить актуальный `origin/main`; не считать SHA выше новее Git.
3. Выбрать задачу своей зоны и создать собственную feature-ветку от актуального `main`.
4. Сохранить API compatibility; для #4 и других публичных изменений сначала согласовать контракт.
5. Не выдавать mock-tested ручной vertical slice за live MVP и не запускать scheduler в рамках manual-sync MR.
6. После задачи обновить CURRENT_STATE/HANDOFF с фактическими tests, commit/MR и блокерами.

## 6. Документационный MR

Эта актуализация подготовлена отдельной веткой `feat/kimi/yandex-reliability-handoff`, чтобы не смешивать handoff с уже объединенным функциональным !12. Merge этой документационной ветки отдельно не выполнялся в рамках разрешения !10–!12.
