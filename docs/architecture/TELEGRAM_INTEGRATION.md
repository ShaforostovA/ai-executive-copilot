# ADR: Telegram-бот и система уведомлений (RC5)

Дата: 10.12.2026. Статус: **accepted for mock-tested implementation**. Автор: Claude Code. Live Telegram не подключался.

Связанные документы: [TELEGRAM_API_CONTRACT.md](../TELEGRAM_API_CONTRACT.md), [TELEGRAM_NOTIFICATION_WORKER.md](../TELEGRAM_NOTIFICATION_WORKER.md), [TELEGRAM_LIVE_ACCEPTANCE.md](../TELEGRAM_LIVE_ACCEPTANCE.md), [RC5_HANDOFF.md](../RC5_HANDOFF.md).

## 1. Контекст

Почтовый MVP (RC3) сохраняет письма (`source_messages`) и структурированный AI-анализ (`analysis_results`: score, summary, importance_reason, next_step) в PostgreSQL. RC4 (Kimi) параллельно добавляет календарь. RC5 добавляет Telegram как **дополнительный интерфейс** существующего ассистента: уведомления, дайджесты и команды строятся только на сохраненных данных, без новых GigaChat completions.

Ограничения среды: VPS 2 vCPU / 3.8 GiB, модульный монолит FastAPI + PostgreSQL, Redis/Celery не используются (ADR-B07), реальные внешние API в разработке и CI не вызываются.

## 2. Решения

### R1. Отдельный процесс `telegram-service`, общий код backend

Бот и worker запускаются отдельным процессом из того же Python-пакета и Docker image backend:

```
python -m copilot_api.telegram bot      # long polling + команды
python -m copilot_api.telegram worker   # outbox producer + dispatcher + digest scheduler
python -m copilot_api.telegram all      # оба цикла в одном процессе (рекомендуемо для VPS)
```

Сбой или зависание Telegram не влияет на FastAPI: API только пишет/читает PostgreSQL. Отдельный образ не нужен — используется backend image с другой командой. Compose-сервис предлагается отдельным файлом `infra/compose.telegram.yml` (существующие Compose-файлы не меняются).

### R2. Тонкий HTTP-клиент Bot API на `httpx` вместо aiogram (пока)

Проверено: aiogram 3.34 совместим с Python 3.13 и pydantic 2.14, но добавляет `aiohttp`, `aiofiles`, `magic-filter` и их транзитивные зависимости в общий `requirements.lock`. Для 9 команд, inline-кнопок и long polling достаточно 5 методов Bot API (`getMe`, `getUpdates`, `sendMessage`, `editMessageText`, `answerCallbackQuery`, плюс `setMyCommands`). `httpx` уже используется проектом (GigaChat), а собственная обработка ошибок нужна outbox-у в любом случае (429 `retry_after`, 403 blocked, неоднозначные сетевые сбои).

Поэтому:

- `TelegramTransport` — Protocol; реализации `HttpTelegramTransport` (httpx, HTTPS, timeout) и `MockTelegramTransport` (in-memory / PostgreSQL sink для demo).
- Ошибки нормализуются: `TelegramRetryAfter(seconds)`, `TelegramForbidden` (бот заблокирован / chat недоступен), `TelegramBadRequest`, `TelegramNetworkError(ambiguous: bool)`.
- Переход на aiogram возможен позже заменой реализации transport без изменения сервисов и БД.

### R3. Long polling по умолчанию, webhook — опционально позже

Long polling не требует публичного HTTPS endpoint, работает локально и за NAT. `getUpdates` и webhook взаимоисключающие. Polling выполняет **один** экземпляр: PostgreSQL session-level advisory lock `telegram:poller`; второй экземпляр ждет. Offset (`last_update_id + 1`) хранится в PostgreSQL (`telegram_bot_state`) и коммитится после обработки update, поэтому перезапуск не теряет и не дублирует уже подтвержденные updates. Webhook добавляется только при доказанной нагрузке; тогда понадобится secret token и проверка `X-Telegram-Bot-Api-Secret-Token`.

### R4. Безопасная привязка в два шага

1. Пользователь в веб-приложении создает одноразовый токен: 32 байта `secrets.token_urlsafe` (43 символа, допустимый алфавит deep link `[A-Za-z0-9_-]`, ≤ 64). В БД хранится только SHA-256. TTL 10 минут, у владельца не более одного активного токена (новый инвалидирует старые).
2. Пользователь открывает `https://t.me/<bot>?start=<token>` или отправляет `/start <token>`. Бот в **одной транзакции** с `SELECT … FOR UPDATE` помечает токен использованным (`consumed_at`) и создает ожидающую привязку `PENDING` с Telegram user id и chat id (только `chat.type == "private"`).
3. Владелец подтверждает привязку в веб-приложении (видит Telegram username и последние цифры id). Только после этого статус `ACTIVE` и уведомления разрешены. Pending истекает через 10 минут.

Защита:

- Токен неугадываем (256 бит); перебор дополнительно ограничен: не более 5 неверных `/start` от одного Telegram user за 10 минут (in-process sliding window + ответ без подсказок), создание токенов — 5 в минуту на владельца.
- Повторное использование невозможно: `consumed_at IS NULL AND expires_at > now()` проверяется под row lock; уникальный индекс по `token_hash`.
- Один Telegram user может быть привязан только к одному аккаунту; один аккаунт — к одному Telegram (partial unique indexes по `status IN ('PENDING','ACTIVE')`). Повторная привязка: новый токен → новый pending → подтверждение заменяет старую привязку (старая `REVOKED`).
- Username, email, имя не используются для привязки. Tenant/owner берутся только из server session (веб) или из `telegram_links` по Telegram user id (бот).
- Каждая команда бота заново находит `ACTIVE` link по `from.id` и проверяет `chat.id == link.chat_id`; групповые чаты и каналы игнорируются.

### R5. Notification outbox в PostgreSQL

Таблица `notification_outbox` — единственная очередь. Источники событий (`NotificationSource`) только **ставят** записи с уникальным `dedup_key` (`ON CONFLICT DO NOTHING`), отправкой занимается dispatcher.

Статусы: `PENDING → SENDING → SENT`; `PENDING → DEFERRED` (тишина/mute) → `PENDING`; ошибки: `RETRY` (с `next_attempt_at`), `FAILED` (исчерпаны попытки / постоянная ошибка), `CANCELLED` (unlink, отключенная категория), `SKIPPED` (не прошла фильтр настроек на момент отправки).

Захват: `SELECT … FOR UPDATE SKIP LOCKED LIMIT :batch` по `status IN ('PENDING','RETRY') AND next_attempt_at <= now()` плюс зависшие `SENDING` с истекшим `lease_until`. Несколько worker безопасны.

**Семантика доставки — at-least-once с минимизацией дублей**, exactly-once не обещается. Telegram Bot API не принимает ключ идемпотентности: если запрос ушел, а ответ потерян (timeout после отправки, разрыв соединения, падение процесса между ответом и commit), повтор может создать второе сообщение. Минимизация: lease 60 секунд, запись `SENT` сразу после ответа, повтор неоднозначных сетевых ошибок не чаще 1 раза в 5 минут, максимум 5 попыток, дедупликация постановки по `dedup_key`.

### R6. Источники уведомлений без изменения чужих модулей

Почтовый scheduler и workflow Kimi **не меняются**. `AnalysisNotificationSource` периодически читает новые `analysis_results` владельцев с активной привязкой по водяному знаку `(created_at, id)` из `notification_state`. При первой привязке водяной знак ставится на текущий момент — история не рассылается.

| Категория | Источник | Сейчас |
|---|---|---|
| `URGENT_EMAIL` срочное письмо | score ≥ 80, `source_type` почты | реализовано |
| `IMPORTANT_EVENT` важное событие | score ≥ `min_score`, не срочное | реализовано |
| `INTEGRATION_ERROR` ошибка интеграции | `connections.status IN (ERROR, DEGRADED)` | реализовано (одно уведомление в сутки на connection/status) |
| `MORNING_DIGEST` / `EVENING_SUMMARY` | `DigestService`, детерминированно | реализовано |
| `DEADLINE` приближающийся дедлайн | `deadline_event_ids` RC4 (календарь, 72 ч); в письмах срока нет → Issue | реализовано для календаря (этап 7) |
| `IMPORTANT_MEETING` важная встреча | AI-анализ события календаря, score ≥ `min_score` | реализовано (этап 7) |
| `MEETING` предстоящая встреча, `SCHEDULE_CONFLICT` конфликт | `CalendarFeed` (контракт RC4 `CalendarEventsResponse`) | реализовано (этап 7); без RC4 — честное «недоступно» |
| `TEST` тестовое | кнопка в веб-интерфейсе | реализовано |

Этап 7: `CalendarFeed` читает RC4 через `CalendarService.events` (только после merge RC4), в тестах — fixtures в форме контракта. Outbox не менялся; детали ключей, обновления и отмены — `docs/RC5_HANDOFF.md` §2.1.

### R7. Настройки и приватность

`notification_settings` на владельца. По умолчанию:

- режим содержимого **`MINIMAL`**: категория, оценка важности, время и ссылка в веб-приложение, без темы, текста и AI-резюме;
- `STANDARD` (явное включение): AI-резюме и предложенное действие;
- `EXTENDED` (явное включение): дополнительно тема письма и причина важности.

Полный текст писем в Telegram **не отправляется ни в каком режиме**. Текст сообщения формируется в момент отправки по актуальным настройкам и данным; в outbox хранятся только ссылки (`analysis_id`, `source_id`) и служебные поля. Timezone — из закрытого списка российских IANA-зон с фиксированным смещением (на Windows без `tzdata` используется встроенная таблица смещений, Россия не переходит на летнее время с 2014 г.).

Тишина (`quiet_start`–`quiet_end`, может переходить через полночь) и `muted_until` откладывают отправку (`DEFERRED` до конца окна), а не отменяют ее. Отключенная категория или `min_score` выше оценки → `SKIPPED`.

### R8. Дайджесты детерминированные

`DigestService` строит утренний дайджест и вечернюю сводку из сохраненных `analysis_results`, `connections` и `CalendarFeed` (встречи, конфликты, дедлайны) без вызовов GigaChat. Планировщик в worker раз в минуту проверяет владельцев с включенным дайджестом и локальным временем ≥ `morning_time` и ставит `digest:morning:<локальная дата>` (дедупликация по дате). AI-резюмирование дайджеста не реализовано; при необходимости будет отдельной функцией с существующим `AIRequest` budget.

«Необработанных» событий в модели нет, поэтому дайджест показывает новые события за период (с прошлого дайджеста, но не более 24 часов).

### R9. Rate limits и ограничения нагрузки

Официальный FAQ Telegram: не чаще ~1 сообщения в секунду в одном чате и ~30 сообщений в секунду суммарно, при превышении — 429. Worker: глобальный token bucket 25 сообщений/с на процесс, интервал 1,1 с на chat, `asyncio.Semaphore(4)` на одновременные запросы, batch ≤ 50 за цикл. На 429 запись получает `next_attempt_at = now + retry_after`, а весь dispatcher делает паузу `retry_after`.

### R10. Секреты

`COPILOT_TELEGRAM_BOT_TOKEN` — только серверная переменная окружения, `SecretStr`, не возвращается API, не попадает во frontend, логи и исключения: URL запросов к Bot API содержит токен, поэтому transport логирует только имя метода и код ошибки, а `httpx` исключения пересоздаются без URL. Токены привязки в логи не пишутся.

## 3. Компоненты

```
copilot_api/telegram/
  settings.py        TelegramSettings (COPILOT_TELEGRAM_*), отдельно от core Settings
  models.py          SQLAlchemy модели RC5 (общая Base)
  transport.py       TelegramTransport, HttpTelegramTransport, MockTelegramTransport, ошибки
  linking.py         TelegramLinkService (токены, pending, confirm, unlink)
  bot.py             BotService (команды, inline-кнопки), polling runner
  __main__.py        CLI: bot | worker | all
copilot_api/notifications/
  categories.py      категории, режимы содержимого, временные зоны
  settings_service.py настройки уведомлений
  sources.py         NotificationSource: analyses, integration errors, calendar; reconciliation
  calendar_feed.py   CalendarFeed: RC4 adapter, fixtures, unavailable
  outbox.py          постановка, захват, статусы, история
  rendering.py       тексты сообщений (HTML escape, лимит 4096)
  digest.py          DigestService
  worker.py          producer + digest scheduler + dispatcher
copilot_api/routers/telegram.py, notifications.py   веб API
```

Модели регистрируются в общей `Base.metadata` импортом из `copilot_api.telegram.models`. Миграция `rc5_20261210_0001` (down_revision `20261126_0002`) создает только новые таблицы.

## 4. Таблицы

| Таблица | Назначение | Ключевые ограничения |
|---|---|---|
| `telegram_link_tokens` | одноразовые токены | `token_hash` unique, `expires_at`, `consumed_at` |
| `telegram_links` | привязка owner ↔ Telegram user/chat | partial unique (org, owner) и (telegram_user_id) для `PENDING/ACTIVE` |
| `notification_settings` | настройки владельца | PK (organization_id, owner_id) |
| `notification_state` | водяные знаки и даты дайджестов | PK (organization_id, owner_id) |
| `notification_outbox` | очередь и история доставки | unique (organization_id, owner_id, dedup_key); index (status, next_attempt_at) |
| `telegram_bot_state` | offset long polling | singleton row |
| `telegram_mock_messages` | sink mock transport для local demo/tests | используется только при `transport=mock` |

## 5. Влияние на общие файлы (координация с RC4)

Минимальные изменения общих файлов, перечислены в GitLab Issue:

- `backend/src/copilot_api/routers/__init__.py` — подключение двух новых routers;
- `backend/alembic/env.py` — импорт моделей RC5 в metadata;
- `backend/src/copilot_api/main.py` — не меняется: процесс бота отдельный;
- `frontend/src/App.tsx` — маршрут `/notifications` и пункт навигации; `frontend/src/pages/IntegrationsPage.tsx` — одна строка с `<TelegramIntegrationCard />`;
- `.gitlab-ci.yml` — **не меняется**; запуск новых PostgreSQL tests в CI предлагается через Issue Kimi (сейчас CI запускает только `test_postgresql_auth.py`).

Миграции: RC4 `20261210_0003` и RC5 `rc5_20261210_0001` (→ `rc5_20261210_0002`) ответвлены от `20261126_0002`. После объединения обоих MR потребуется merge migration (`alembic merge`), порядок согласуется с владельцем.

## 6. Отклоненные альтернативы

- **Redis/Celery/RabbitMQ** — избыточны для единиц сообщений в минуту; PostgreSQL `SKIP LOCKED` достаточно.
- **Webhook внутри FastAPI** — требует публичного HTTPS и смешивает сбои бота с API.
- **Привязка по username/телефону** — небезопасна.
- **Генерация дайджеста GigaChat** — платно, недетерминированно, не нужно для MVP.
- **MTProto/клиентский API** — вне scope, требует пользовательской сессии.
