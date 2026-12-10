# RC5 Handoff — Telegram и уведомления (Claude Code)

Дата: 10.12.2026. Общий `docs/HANDOFF.md` не переписывается (его ведет Kimi); этот документ — единственный handoff модуля RC5.

База: `origin/main@7cfb782` (`v0.1.0-rc3` + local demo RC4). Live Telegram, GigaChat, Яндекс IMAP/Calendar не вызывались. VPS не изменялся. Release tag RC5 не создавался.

## 1. Этапы и ветки (stacked)

Каждая ветка основана на предыдущей; MR открываются в `main`, порядок merge — сверху вниз. После merge предыдущей ветки следующий MR автоматически содержит только свои изменения.

| # | Ветка | Commit | Содержание |
|---|---|---|---|
| 1 | `feat/claude/rc5-telegram-architecture` | `2d4b03d` | ADR, API contract |
| 2 | `feat/claude/rc5-telegram-linking` | `d467a37` | модели, миграция, transport, привязка, `/telegram` API |
| 3 | `feat/claude/rc5-notification-outbox` | `9a8c4b9` | outbox, worker, настройки, дайджесты, `/notifications` API |
| 4 | `feat/claude/rc5-telegram-bot` | `7611755` | команды бота, polling, CLI, `compose.telegram.yml` |
| 5 | `feat/claude/rc5-telegram-frontend` | `a80d945` | Telegram card, страница уведомлений, Vitest, Playwright |
| 6 | `feat/claude/rc5-docs-regression` | последняя | worker/live-acceptance docs, handoff, regression |

MR и Issues: см. GitLab с меткой `rc5`. Merge выполняет владелец после согласования порядка RC4/RC5.

## 2. Реализовано (mock-tested)

- Привязка Telegram: одноразовый токен (256 бит, SHA-256 в БД, TTL 10 мин, атомарное использование под row lock), только личные чаты, подтверждение владельцем в вебе, один Telegram ↔ один аккаунт, безопасная повторная привязка, отвязка из веба и бота, отмена очереди.
- Telegram transport: `httpx` Bot API + mock (in-memory / PostgreSQL sink). Нормализованные ошибки 429/403/409/5xx/сеть (ambiguous). Bot token не попадает в API, frontend, логи (фильтр `httpx`).
- Notification outbox: dedup, `SKIP LOCKED`, lease, retry/backoff, 429 pause, rate limits, `DEFERRED` для тишины/mute, `SKIPPED` по настройкам, `CANCELLED` после unlink, `FAILED` + revoke при блокировке бота. At-least-once, дубли документированы.
- Источники: новые анализы писем (без истории до привязки), ошибки интеграций (раз в сутки), утренний дайджест и вечерняя сводка (детерминированно, без GigaChat).
- Настройки: категории, `min_score`, режим содержимого (`MINIMAL` по умолчанию), часовой пояс (российские зоны, работает без `tzdata`), дайджесты, тишина, mute.
- Бот: `/start /help /status /important /summary /today /settings /mute /unlink`, inline-кнопки, проверка владельца каждой команды.
- Frontend: карточка Telegram на «Интеграциях», страница `/notifications` с историей доставки; demo-имитация `/start` в mock-режиме.

## 3. Проверки (Linux, Python 3.13 + `requirements.lock`, Node 22 / npm 10)

| Проверка | Результат |
|---|---|
| Ruff check / format, compileall, `pip check` | PASS |
| Backend unit (вся папка `tests`, без integration) | 104 passed (77 существующих + 27 RC5) |
| PostgreSQL integration | 56 passed (28 существующих `test_postgresql_auth.py` + 28 RC5) |
| Alembic `downgrade base` → `upgrade head`; drift RC5 таблиц | PASS; drift только в существующих `auth_sessions`/`organizations` (было до RC5) |
| Пробное объединение с `feat/kimi/calendar-persistence` | конфликт только в `routers/__init__.py` (тривиальный), 2 heads → merge revision → 172 backend tests passed |
| Frontend ESLint / TypeScript | PASS |
| Vitest | 93 passed (78 + 15 RC5) |
| Playwright desktop + mobile | 24 passed, 4 live skipped (18 существующих + 6 RC5); real-backend сценарий через `mock_vertical_slice_server.py`, как в CI |
| Vite/PWA build, `npm audit` | PASS, 0 vulnerabilities |
| `docker compose … compose.telegram.yml --profile telegram config` | PASS |
| Docker builds | **не выполнялись**: Docker Hub недоступен из среды Claude |
| GitLab CI | **CI BLOCKED** — исчерпана квота shared runners; self-hosted runner настраивает Kimi |

PostgreSQL 16 локально вместо 17 (Docker Hub недоступен). Сквозной сценарий «synthetic письмо → mock AI → PostgreSQL → outbox → mock Telegram → SENT» покрыт `test_end_to_end_mail_analysis_to_mock_telegram`.

Команды:

```
cd backend
ruff check src tests alembic && ruff format --check src tests alembic
COPILOT_TEST_DATABASE_URL=postgresql+asyncpg://…/copilot_test pytest -q tests
cd ../frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build
E2E_DEMO_PASSWORD=ci_frontend_only npm run test:e2e   # backend: mock_vertical_slice_server.py
```

Новые PostgreSQL tests: `tests/integration/test_rc5_*_postgres.py`. **Текущий CI запускает только `test_postgresql_auth.py`** — нужно добавить RC5 файлы (Issue для Kimi).

## 4. Миграции

- `rc5_20261210_0001` (down_revision `20261126_0002`): `telegram_link_tokens`, `telegram_links`, `notification_settings`, `notification_state`, `notification_outbox`, `telegram_bot_state`, `telegram_mock_messages`. Только новые таблицы, существующие не меняются.
- RC4 `20261210_0003` ответвлена от той же ревизии. После merge обоих: `alembic merge -m "merge RC4 calendar and RC5 telegram" 20261210_0003 rc5_20261210_0001` (пустая merge revision, проверено локально), затем `alembic heads` = 1.

## 5. API (additive)

`/api/v1/telegram/*`, `/api/v1/notifications/*` — см. `docs/TELEGRAM_API_CONTRACT.md`. Существующие endpoints и schemas не изменены. Перенос в общий `API_CONTRACT.md` — после merge, по согласованию с Kimi.

## 6. Общие файлы (минимальные правки)

- `backend/src/copilot_api/routers/__init__.py` — подключение двух routers (конфликт с RC4 тривиален: оставить обе пары строк).
- `backend/alembic/env.py` — импорт моделей RC5 (иначе autogenerate предложит удалить таблицы).
- `frontend/src/lib/api.ts` — `export` для `request`/`postJson`.
- `frontend/src/App.tsx` — маршрут и пункт меню «Уведомления»; `frontend/src/pages/IntegrationsPage.tsx` — `<TelegramIntegrationCard />`.
- `.gitlab-ci.yml`, `main.py`, `core/config.py`, Yandex scheduler, GigaChatProvider, Dashboard — **не менялись**.

## 7. Зависимости от RC4 и следующие шаги

1. **Календарь** (встречи, конфликты в дайджесте, `/today`, категории `MEETING`/`SCHEDULE_CONFLICT`): реализовать `CalendarAgendaSource` поверх `calendar_events` после merge RC4 (#6). Сейчас `UnavailableCalendarSource` честно сообщает «Календарь еще не подключен к уведомлениям».
2. **Дедлайны**: в `analysis_results` нет срока. Нужна согласованная доработка AI-схемы (Issue); до этого категория отображается как недоступная.
3. **CI**: включить RC5 integration tests в `backend:integration`.
4. **Live acceptance**: `docs/TELEGRAM_LIVE_ACCEPTANCE.md`, только с отдельным тестовым ботом и разрешения владельца.
5. После подключения self-hosted runner: rebase/обновить ветки от `main`, разрешить конфликт routers, добавить merge migration, повторно прогнать pipelines.

## 8. Локальный запуск

```
# API и frontend — как в docs/LOCAL_DEMO.md, плюс переменные:
COPILOT_TELEGRAM_TRANSPORT=mock
COPILOT_TELEGRAM_BOT_USERNAME=copilot_demo_bot   # только для текста deep link
# worker (дайджесты, уведомления о новых анализах) — отдельным процессом:
python -m copilot_api.telegram worker
```

В mock-режиме привязка проверяется кнопкой «Имитировать /start», тестовое уведомление доставляется сразу, сообщения бота видны в карточке Telegram. `mock` запрещен при `COPILOT_ENVIRONMENT=production`.

## 9. Ограничения

- Exactly-once доставка невозможна: Bot API без идемпотентности; возможны редкие дубли при неоднозначных сетевых сбоях.
- Rate limits координируются в пределах процесса; рекомендуется один worker на VPS.
- «Необработанных» событий в модели нет — дайджест берет новые за период.
- Webhook не реализован (long polling достаточно); AI-резюмирование дайджеста не реализовано.
- `tzdata` не добавлялась: используется встроенная таблица российских зон.
