# RC5 Telegram — протокол реальных приемочных испытаний

Статус: **не выполнялось**. Все проверки RC5 до сих пор mock-tested. Live-испытание проводит владелец проекта (или по его отдельному письменному разрешению) на локальном окружении, не на production VPS.

## 1. Границы

- Отдельный тестовый бот, созданный через официальный [@BotFather](https://t.me/BotFather); production-бот не используется.
- Отдельная локальная PostgreSQL база (например, `copilot_live_tg`), synthetic пользователь и synthetic данные. Реальные письма не нужны: события создаются seed-скриптом или mock vertical slice.
- GigaChat и Яндекс IMAP не вызываются (`COPILOT_GIGACHAT_ENABLED=false`, mock vertical slice).
- Bot token хранится только в локальном `.env.live-telegram` вне Git; в чат, MR, Issues и логи не копируется. После испытания токен отзывается через BotFather (`/revoke`).

## 2. Подготовка

1. В BotFather: `/newbot` → имя `AI Executive Co-pilot Test` → username вида `copilot_test_<suffix>_bot`.
2. Локальный файл `.env.live-telegram` (не коммитить):

   ```
   COPILOT_DATABASE_URL=postgresql+asyncpg://copilot:<local>@127.0.0.1:55432/copilot_live_tg
   COPILOT_ENVIRONMENT=development
   COPILOT_TELEGRAM_TRANSPORT=live
   COPILOT_TELEGRAM_BOT_TOKEN=<token из BotFather>
   COPILOT_TELEGRAM_BOT_USERNAME=copilot_test_<suffix>_bot
   COPILOT_TELEGRAM_WEB_APP_URL=http://127.0.0.1:5173
   ```

3. `cd backend && alembic upgrade head`, `python scripts/seed_demo_data.py`.
4. Запуск: API (`mock_vertical_slice_server.py` или `uvicorn`) и Vite — как в `docs/LOCAL_DEMO.md`; отдельно `python -m copilot_api.telegram all` с теми же переменными.

## 3. Сценарии и ожидаемый результат

| # | Шаг | Ожидается |
|---|---|---|
| L1 | Веб → Интеграции → Telegram → «Подключить Telegram» | deep link `https://t.me/<bot>?start=<token>`, срок 10 минут |
| L2 | Открыть ссылку на телефоне, «Старт» | бот отвечает «Запрос на подключение получен…»; в вебе статус «Ожидает подтверждения», виден `@username` и последние цифры id |
| L3 | Повторно открыть ту же ссылку | «Код подключения недействителен или устарел» |
| L4 | «Подтвердить» в вебе | статус «Подключено»; `/status` в боте показывает подключение |
| L5 | «Отправить тестовое уведомление» | сообщение в Telegram ≤ 10 с; история — «Доставлено» |
| L6 | Synthetic письмо со score ≥ 80 (mock sync) | уведомление «Срочное письмо» в режиме MINIMAL без темы и текста |
| L7 | Режим «Стандартный», новое событие | AI-резюме и действие, без темы и тела письма |
| L8 | `/important`, `/summary`, `/today`, `/settings`, `/mute` | ответы из сохраненных данных; календарь «не подключен»; кнопки меняют настройки |
| L9 | Добавить бота в группу и отправить `/status` | «Бот работает только в личном чате», данные не раскрываются |
| L10 | `/mute` → «1 час», новое событие | уведомление `DEFERRED`, приходит после окончания mute |
| L11 | Заблокировать бота в Telegram, создать событие | доставка `FAILED forbidden`, привязка отозвана, очередь отменена |
| L12 | Разблокировать, привязать заново, `/unlink` → «Да» | привязка `REVOKED`, команды отвечают «не подключен» |
| L13 | Остановить и запустить `telegram all` | offset сохранен, старые команды не обрабатываются повторно |

## 4. Наблюдение и критерии PASS

- В логах telegram-service и API нет bot token (`bot<redacted>`), токенов привязки, тем и тел писем.
- `notification_outbox`: нет дублей `dedup_key`, нет строк в `SENDING` после завершения.
- Ни одного вызова GigaChat (`ai_requests` не растет при командах и дайджестах).
- Нарушение любого пункта фиксируется как FAIL с описанием, без повторов «до зеленого».

## 5. Завершение

1. `/revoke` токена в BotFather или удаление тестового бота.
2. Удаление `.env.live-telegram` и тестовой базы.
3. Результаты (PASS/FAIL по таблице, версии, commit SHA, без токенов и персональных данных) — в `docs/RC5_HANDOFF.md`.
