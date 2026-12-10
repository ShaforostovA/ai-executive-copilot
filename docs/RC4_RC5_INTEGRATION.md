# RC4 + RC5 integration status

Дата: 10.12.2026. Это статус отдельной локальной integration branch, не разрешение на merge Claude MR.

## 1. Граф зависимостей

```text
main / RC3 + local demo (!27)
└── !28 Calendar provider
    └── !29 Calendar persistence/sync/scheduler
        └── !30 Calendar frontend
            └── !31 Calendar AI + общий Dashboard
                └── !33 RC4 final regression/docs

!32 Self-hosted runner + CI optimization — независимая infrastructure ветка,
но обязательна для восстановления проверяемого merge pipeline.

Claude stacked RC5:
2d4b03d architecture → d467a37 linking → 9a8c4b9 outbox →
7611755 bot → a80d945 frontend → a8822dd docs/regression
```

Предпочтительный merge order: зарегистрировать runner → полный CI !32 → merge !32 → последовательно !28, !29, !30, !31, !33 с полным CI → синхронизировать финальную RC5 ветку обычным merge → повторить joint regression → merge RC5 только после отдельного разрешения владельца.

Если RC4 и RC5 публикуются как merge commits без squash, уже включенные commits не дублируются в diff. После каждого merge следующая зависимая ветка синхронизируется обычным `merge origin/main`, без force push/rebase опубликованной истории.

## 2. Фактическое локальное объединение

Integration branch `integration/kimi/rc4-rc5` основана на RC4 final `220f017` и содержит обычный merge последней доступной RC5 `a8822ddca0a12dfc0953c5ffb52e8e4529d5ba28`.

**Финальная ветка `feat/claude/rc5-calendar-notifications` и commit `1748297` на момент проверки отсутствуют на GitLab.** Поэтому новые calendar notification flows из финальной RC5 ветки пока NOT TESTED. Доступная RC5 содержит `UnavailableCalendarSource` и не претендует на календарную интеграцию.

Конфликты и решения:

- `backend/src/copilot_api/routers/__init__.py`: оставлены Calendar + Telegram + Notifications routers.
- `frontend/src/pages/IntegrationsPage.tsx`: сохранены `YandexCalendarIntegration` и `TelegramIntegrationCard`.
- `frontend/e2e/dashboard.spec.ts`: mail source выбирается по заголовку карточки, а не `.first()` после объединения Dashboard с календарем.
- `App.tsx`/`api.ts`: объединились автоматически, сохранены Calendar и Notifications.

## 3. Alembic

До merge: `20261210_0003` (RC4) и `rc5_20261210_0001` (RC5) имеют общего родителя `20261126_0002`.

После появления обеих ветвей добавлена пустая merge revision `20261210_0004` с `down_revision=(20261210_0003, rc5_20261210_0001)`. Новых tables/columns в merge revision нет. `alembic heads` возвращает только `20261210_0004`.

Проверено на PostgreSQL 17: schema RC3 `20261126_0002` + существующий synthetic user → upgrade merged head с сохранением user → downgrade base. Это не production migration/restore.

## 4. Совместные результаты

- Backend unit: **114 passed**.
- Все PostgreSQL integration files: **61 passed**, включая RC4 calendar и доступные RC5 linking/outbox/bot flows.
- Backend всего: **175 passed**.
- Frontend Vitest: **100 passed**.
- Playwright desktop/mobile: **26 passed + 4 live skipped**.
- Итого: **301 passed**.
- Ruff/format/compileall/pip check, ESLint/TypeScript, Vite/PWA build — PASS.
- Backend/frontend Docker builds и production+VPS+Telegram Compose config — PASS.
- `npm audit` — 0 vulnerabilities.
- Tenant isolation, AI budget, notification idempotency/worker behavior покрыты существующими tests. Mock Telegram delivery не считается live Telegram.

## 5. Блокеры

- Shared Runner quota: RC4/RC5 MR pipelines failed с `ci_quota_exceeded`; никакой MR не объединен без success.
- Требуется project runner по `docs/SELF_HOSTED_RUNNER.md`. `backend:test:postgresql` теперь запускает весь `backend/tests/integration`.
- Нужна публикация `feat/claude/rc5-calendar-notifications`; затем обычный merge ее в integration branch и повторный полный suite.
- Реальные Yandex/GigaChat/Telegram/VPS не вызывались. Release tags и production deployment не выполнялись.
