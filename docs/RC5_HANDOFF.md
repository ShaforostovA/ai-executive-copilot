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
| 6 | `feat/claude/rc5-docs-regression` | `a8822dd` | worker/live-acceptance docs, handoff, regression |
| 7 | `feat/claude/rc5-calendar-notifications` | последняя | календарные уведомления по контракту RC4 (`docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md`), миграция `rc5_20261210_0002` |

MR и Issues: см. GitLab с меткой `rc5`. Merge выполняет владелец после согласования порядка RC4/RC5.

## 2. Реализовано (mock-tested)

- Привязка Telegram: одноразовый токен (256 бит, SHA-256 в БД, TTL 10 мин, атомарное использование под row lock), только личные чаты, подтверждение владельцем в вебе, один Telegram ↔ один аккаунт, безопасная повторная привязка, отвязка из веба и бота, отмена очереди.
- Telegram transport: `httpx` Bot API + mock (in-memory / PostgreSQL sink). Нормализованные ошибки 429/403/409/5xx/сеть (ambiguous). Bot token не попадает в API, frontend, логи (фильтр `httpx`).
- Notification outbox: dedup, `SKIP LOCKED`, lease, retry/backoff, 429 pause, rate limits, `DEFERRED` для тишины/mute, `SKIPPED` по настройкам, `CANCELLED` после unlink, `FAILED` + revoke при блокировке бота. At-least-once, дубли документированы.
- Источники: новые анализы писем (без истории до привязки), ошибки интеграций (раз в сутки), утренний дайджест и вечерняя сводка (детерминированно, без GigaChat).
- Настройки: категории, `min_score`, режим содержимого (`MINIMAL` по умолчанию), часовой пояс (российские зоны, работает без `tzdata`), дайджесты, тишина, mute.
- Бот: `/start /help /status /important /summary /today /settings /mute /unlink`, inline-кнопки, проверка владельца каждой команды.
- Frontend: карточка Telegram на «Интеграциях», страница `/notifications` с историей доставки; demo-имитация `/start` в mock-режиме.
- Календарь (этап 7, контракт Kimi из `feat/kimi/rc4-final-regression@220f017`, см. раздел 2.1).

### 2.1. Календарные уведомления (этап 7)

Источник данных — `CalendarFeed` (`notifications/calendar_feed.py`) в форме `CalendarEventsResponse` RC4. RC5 не читает таблицы RC4 напрямую и не меняет код RC4:

- `RC4CalendarFeed` — после merge RC4 вызывает `CalendarService.events` (только PostgreSQL, owner-scoped; CalDAV client и credentials не создаются). Без RC4 — `UnavailableCalendarFeed` с честной причиной «Календарь RC4 еще не объединен с уведомлениями RC5». Если календарь не подключен — «Яндекс Календарь не подключен».
- `FixtureCalendarFeed` + `tests/rc5_calendar_fixtures.py` — mock fixtures по контракту (recurring, отмена, конфликты, дедлайны).

| Категория | Когда | Dedup key |
|---|---|---|
| `MEETING` | за `meeting_lead_minutes` (5–240, по умолчанию 15) до начала; all-day не напоминаются | `upcoming_meeting:<source_id>:<sha256(occurrence_id)[:16]>:<start>-<end>` |
| `IMPORTANT_MEETING` | новый AI-анализ события календаря со `score ≥ min_score`, событие в будущем | `important_meeting:<source_id>:<analysis_id>` |
| `SCHEDULE_CONFLICT` | пара пересекающихся событий в ближайшие 72 ч, один раз на пару | `schedule_conflict:<event_a>:<event_b>:<ver_a>:<ver_b>` (event IDs в каноническом порядке) |
| `DEADLINE` | событие из `deadline_event_ids` RC4 (72 ч) | `deadline_approaching:<source_id>:<occ>:<ver>` |

- Повторов по одному occurrence нет: ключ включает occurrence и версию (start/end); `ON CONFLICT DO NOTHING`.
- Изменение события: queued уведомления старой версии → `CANCELLED` (`source_changed`), создается новое с пометкой «время/срок изменен». Отмена/удаление → `CANCELLED`. Dispatcher перепроверяет событие перед отправкой (событие уже началось → `SKIPPED`, `expired`).
- Уже доставленное напоминание о перенесенном или отмененном событии редактируется через `editMessageText` («Событие отменено…» / «Время события изменилось…»), один раз, без новых сообщений.
- RC4 при изменении содержания удаляет старый `AnalysisResult` — queued `IMPORTANT_MEETING` по нему отменяется.
- Приватность: `MINIMAL` — без названий встреч; `STANDARD` — название, AI-резюме, действие; `EXTENDED` — плюс место. Описание события, CalDAV href, calendar_id, UID не отправляются никогда (описание отбрасывается уже при разборе).
- Дайджест: утром — встречи до конца дня, вечером — встречи на завтра; конфликты; «Ближайшие дедлайны» (72 ч). `/today` — встречи сегодня + дедлайны. `/status` и `capabilities` показывают доступность календаря для конкретного пользователя.
- `CalendarSyncScheduler` RC4 не используется, `COPILOT_CALENDAR_AUTO_SYNC_ENABLED` не включается; worker RC5 только читает уже синхронизированные данные.

## 3. Проверки (Linux, Python 3.13 + `requirements.lock`, Node 22 / npm 10)

| Проверка | Результат (этап 7) |
|---|---|
| Ruff check / format, compileall, `pip check` | PASS |
| Backend unit (без integration) | 114 passed (77 существующих + 37 RC5) |
| PostgreSQL integration | 67 passed (28 существующих + 39 RC5), 1 module skipped (`test_rc5_rc4_adapter_postgres.py` — выполняется только при наличии RC4) |
| Alembic `downgrade base` → `upgrade head`, 1 head (`rc5_20261210_0002`); drift RC5 | PASS; drift только в существующих `auth_sessions`/`organizations` (было до RC5) |
| **Пробный merge с `origin/feat/kimi/rc4-final-regression@220f017`** (локальная временная ветка, удалена, не push) | конфликты: `routers/__init__.py`, `IntegrationsPage.tsx` (оба тривиальные — оставить обе стороны); 2 heads → пустая merge revision → 1 head; `downgrade base` → `upgrade head` PASS; **194 backend tests passed**, включая RC4 tests и adapter test RC4↔RC5; frontend typecheck/lint PASS, Vitest 101 passed |
| Frontend ESLint / TypeScript | PASS |
| Vitest | 94 passed (78 + 16 RC5) |
| Playwright desktop + mobile | 24 passed, 4 live skipped; real-backend через `mock_vertical_slice_server.py`, как в CI |
| Vite/PWA build | PASS |
| Docker builds | **не выполнялись**: Docker Hub недоступен из среды Claude |
| GitLab CI | **CI BLOCKED** — исчерпана квота shared runners; pipelines запускает владелец |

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

- `rc5_20261210_0001` (down_revision `20261126_0002`): `telegram_link_tokens`, `telegram_links`, `notification_settings`, `notification_state`, `notification_outbox`, `telegram_bot_state`, `telegram_mock_messages`. Только новые таблицы.
- `rc5_20261210_0002` (down_revision `rc5_20261210_0001`): `notification_settings.meeting_lead_minutes SMALLINT NOT NULL DEFAULT 15` + check 5–240. Таблицы RC4 и существующие миграции не меняются.
- RC4 `20261210_0003` ответвлена от `20261126_0002`. После merge обоих в `main` — 2 heads; тот, кто вливается вторым, добавляет пустую merge revision (проверено пробным merge):

```
cd backend
alembic merge -m "merge RC4 calendar and RC5 telegram" --rev-id 20261210_0004_merge_rc4_rc5 20261210_0003 rc5_20261210_0002
alembic heads   # 1 head: 20261210_0004_merge_rc4_rc5
```

Файл merge revision не коммитится в ветки RC5 заранее: без `20261210_0003` Alembic не построит граф.

## 5. API (additive)

`/api/v1/telegram/*`, `/api/v1/notifications/*` — см. `docs/TELEGRAM_API_CONTRACT.md`. Существующие endpoints и schemas не изменены. Перенос в общий `API_CONTRACT.md` — после merge, по согласованию с Kimi.

## 6. Общие файлы (минимальные правки)

- `backend/src/copilot_api/routers/__init__.py` — подключение двух routers (конфликт с RC4 тривиален: оставить обе пары строк).
- `backend/alembic/env.py` — импорт моделей RC5 (иначе autogenerate предложит удалить таблицы).
- `frontend/src/lib/api.ts` — `export` для `request`/`postJson`.
- `frontend/src/App.tsx` — маршрут и пункт меню «Уведомления»; `frontend/src/pages/IntegrationsPage.tsx` — `<TelegramIntegrationCard />`.
- `.gitlab-ci.yml`, `main.py`, `core/config.py`, Yandex scheduler, GigaChatProvider, Dashboard — **не менялись**.

## 7. Зависимости от RC4 и следующие шаги

1. **Порядок merge RC4/RC5** — решение владельца и Kimi (Issue «порядок merge»). Ветки RC4 и RC5 не объединялись; пробный merge — только локально.
2. **Контракт RC4**, на который опирается RC5: `CalendarService.events(principal, start, end)` читает только `self.session`; поля `CalendarEventView`; `deadline_event_ids`; исключение `CANCELLED`; удаление `AnalysisResult` при изменении события; `Connection.provider == "yandex_calendar"`. Изменение любого пункта ломает `RC4CalendarFeed` — это поймает `test_rc5_rc4_adapter_postgres.py`. Предложение: публичная функция чтения событий без построения `CalendarService` (Issue).
3. **Дедлайны из писем**: в `analysis_results` нет срока (Issue про `deadline_at`). Календарные дедлайны работают через эвристику RC4.
4. **CI**: включить `tests/integration` целиком в `backend:integration` (Issue для Kimi).
5. **Live acceptance**: `docs/TELEGRAM_LIVE_ACCEPTANCE.md`, только с отдельным тестовым ботом и разрешения владельца.
6. После подключения self-hosted runner: обновить ветки от `main`, разрешить конфликты `routers/__init__.py` и `IntegrationsPage.tsx`, добавить merge revision, повторно прогнать pipelines.

## 8. Локальный запуск

```
# API и frontend — как в docs/LOCAL_DEMO.md, плюс переменные:
COPILOT_TELEGRAM_TRANSPORT=mock
COPILOT_TELEGRAM_BOT_USERNAME=copilot_demo_bot   # только для текста deep link
# worker (дайджесты, уведомления о новых анализах и событиях календаря) — отдельным процессом:
python -m copilot_api.telegram worker
```

В mock-режиме привязка проверяется кнопкой «Имитировать /start», тестовое уведомление доставляется сразу, сообщения бота видны в карточке Telegram. `mock` запрещен при `COPILOT_ENVIRONMENT=production`.

## 9. Ограничения

- Exactly-once доставка невозможна: Bot API без идемпотентности; возможны редкие дубли при неоднозначных сетевых сбоях.
- Rate limits координируются в пределах процесса; рекомендуется один worker на VPS.
- «Необработанных» событий в модели нет — дайджест берет новые за период.
- Webhook не реализован (long polling достаточно); AI-резюмирование дайджеста не реализовано.
- `tzdata` не добавлялась: используется встроенная таблица российских зон.
