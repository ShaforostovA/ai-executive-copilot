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
| 7 | `feat/claude/rc5-calendar-notifications` | `1748297` | календарные уведомления по контракту RC4 (`docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md`), миграция `rc5_20261210_0002` |
| 8 | `feat/claude/rc5-review-hardening` | последняя | исправления по ревью (`docs/RC5_REVIEW.md`), протокол совместной приемки (`docs/RC4_RC5_JOINT_ACCEPTANCE.md`) |

Публикация: `glab` (аккаунт второго разработчика) скриптом `claude-handoff/rc5-publish/publish-rc5.ps1` — push без force, 7 stacked MR (этапы 1–7) и 4 Issues без дублей; этап 8 — `publish-rc5-stage8.ps1`. MR и Issues — раздел 10. Merge выполняет владелец после согласования порядка RC4/RC5.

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

| Проверка | Результат (этап 8) |
|---|---|
| Ruff check / format, compileall, `pip check` | PASS |
| Backend unit (без integration) | 115 passed |
| PostgreSQL integration | 80 passed (28 существующих + 52 RC5), 1 module skipped (`test_rc5_rc4_adapter_postgres.py` — только при наличии RC4); 3 прогона подряд без нестабильностей |
| Alembic `downgrade base` → `upgrade head`, 1 head (`rc5_20261210_0002`) | PASS; drift только в существующих `auth_sessions`/`organizations` |
| **Объединенный кандидат RC4 + RC5** (локально, не push; `docs/RC4_RC5_JOINT_ACCEPTANCE.md` §11) | 1 head после merge revision; RC3 → кандидат → RC3 без изменения почтовых данных; **208 passed, 1 skipped**; Vitest 101; Playwright desktop 13 + mobile 13 passed (свежая БД на проект); compose 6/6 |
| Frontend ESLint / TypeScript / Vitest / build | PASS / PASS / 94 passed / PASS |
| Playwright desktop + mobile (RC5 без RC4) | 24 passed, 4 live skipped |
| Docker builds | **не выполнялись**: нет доступа к Docker Hub и Docker daemon |
| GitLab CI | **CI BLOCKED** — квота shared runners исчерпана; self-hosted runner — #7 |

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
- RC4 `20261210_0003` ответвлена от `20261126_0002`. Согласованный граф (10.12.2026):

```
20261126_0002 (RC3) ─┬─ 20261210_0003 (RC4)                              ─┐
                     └─ rc5_20261210_0001 ── rc5_20261210_0002 (RC5)      ─┴─ merge revision (Kimi) = единственный head
```

Merge revision создает **Kimi** в интеграционной ветке после публикации всех изменений RC5, с `down_revision = ("20261210_0003", "rc5_20261210_0002")` и пустыми `upgrade/downgrade`. Ветки RC5 (этапы 1–8) и RC8 новых миграций сверх `rc5_20261210_0002` не содержат и merge revision не содержат.

Пробные merge Claude (локально, не публиковались) подтвердили: один head, `downgrade base`/`upgrade head` проходят.

## 5. API (additive)

`/api/v1/telegram/*`, `/api/v1/notifications/*` — см. `docs/TELEGRAM_API_CONTRACT.md`. Существующие endpoints и schemas не изменены. Перенос в общий `API_CONTRACT.md` — после merge, по согласованию с Kimi.

## 6. Общие файлы (минимальные правки)

- `backend/src/copilot_api/routers/__init__.py` — подключение двух routers (конфликт с RC4 тривиален: оставить обе пары строк).
- `backend/alembic/env.py` — импорт моделей RC5 (иначе autogenerate предложит удалить таблицы).
- `frontend/src/lib/api.ts` — `export` для `request`/`postJson`.
- `frontend/src/App.tsx` — маршрут и пункт меню «Уведомления»; `frontend/src/pages/IntegrationsPage.tsx` — `<TelegramIntegrationCard />`.
- `.gitlab-ci.yml`, `main.py`, `core/config.py`, Yandex scheduler, GigaChatProvider, Dashboard — **не менялись**.

## 7. Зависимости от RC4 и следующие шаги

1. **Порядок merge RC4/RC5** — решение владельца и Kimi (Issue «RC4 + RC5: порядок merge…»). Порядок: RC4 (!33) → цепочка RC5; объединение миграций выполняет Kimi (граф — §4). Ветки RC4 и RC5 не объединялись; пробные merge — только локально.
2. **Контракт RC4**, на который опирается RC5: `CalendarService.events(principal, start, end)` читает только `self.session` и требует непустой диапазон; поля `CalendarEventView`; `deadline_event_ids`; исключение `CANCELLED`; удаление `CalendarEventRecord`/`SourceMessage` при отмене и `AnalysisResult` при изменении; `Connection.provider == "yandex_calendar"`. Регрессию поймает `test_rc5_rc4_adapter_postgres.py` (включая перенос и удаление события). Предложение — публичная функция чтения (Issue «RC4 → RC5: публичное чтение событий»).
3. **Вопросы к RC4** (из ревью): `events()` не фильтрует `calendar_calendars.selected`; all-day события считаются конфликтами (RC5 их игнорирует); совместный Playwright на общей БД с лимитом 3 AI-запроса/мин дает 3 failed и на чистой ветке RC4 — нужна изоляция БД между проектами или лимит в E2E (`docs/RC4_RC5_JOINT_ACCEPTANCE.md` §5).
4. **Дедлайны из писем**: в `analysis_results` нет срока (Issue про `deadline_at`).
5. **CI**: Kimi перевел `backend:integration` на весь `tests/integration` (#9); подтвердить на первом pipeline.
6. **Live acceptance**: `docs/TELEGRAM_LIVE_ACCEPTANCE.md`, только с отдельным тестовым ботом и разрешения владельца.
7. После восстановления runner: обновить ветки от `main`, выполнить `docs/RC4_RC5_JOINT_ACCEPTANCE.md`, один pipeline на MR.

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

## 10. Публикация (10.12.2026, `glab`, аккаунт второго разработчика)

| Этап | Ветка | SHA | MR | Target |
|---|---|---|---|---|
| 1 | `feat/claude/rc5-telegram-architecture` | `2d4b03d` | !35 | `main` |
| 2 | `feat/claude/rc5-telegram-linking` | `d467a37` | !36 | этап 1 |
| 3 | `feat/claude/rc5-notification-outbox` | `9a8c4b9` | !37 | этап 2 |
| 4 | `feat/claude/rc5-telegram-bot` | `7611755` | !38 | этап 3 |
| 5 | `feat/claude/rc5-telegram-frontend` | `a80d945` | !39 | этап 4 |
| 6 | `feat/claude/rc5-docs-regression` | `a8822dd` | !40 | этап 5 |
| 7 | `feat/claude/rc5-calendar-notifications` | `1748297` | !41 | этап 6 |
| 8 | `feat/claude/rc5-review-hardening` | `9edc129` + этот документ | !42 | этап 7 |
| RC8 | `feat/claude/rc8-transcription-design` | `7b9f129` | !43 (Draft) | `main` |

Issues: #9 (PostgreSQL tests в CI — Kimi уже перевел pipeline на весь `tests/integration`, осталось подтвердить на первом pipeline), #10 (порядок merge RC4 + RC5, Alembic), #11 (срок в AI-анализе), #12 (публичное чтение событий RC4). Связанные: #6, #7. Все MR — `ci-blocked` до запуска pipeline на self-hosted runner; merge выполняет владелец.
