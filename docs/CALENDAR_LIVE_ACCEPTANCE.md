# Yandex Calendar live acceptance — только после отдельного разрешения

Статус: **NOT TESTED на реальном Yandex Calendar**. Все RC4 проверки выполнены MockTransport/MockCalendarProvider. Не выполнять эти шаги сейчас без нового разрешения владельца.

## 1. Подготовка

- Отдельный technical Yandex account, без личных/корпоративных календарей.
- Два synthetic календаря и synthetic события, включая timed event с `Europe/Moscow`, all-day, weekly RRULE, EXDATE, moved RECURRENCE-ID, conflict и approaching deadline.
- Отдельный app password **типа Calendar**, созданный в Yandex ID. Не использовать Mail app password или основной password.
- Изолированная PostgreSQL и technical application users A/B.
- `COPILOT_YANDEX_AUTO_SYNC_ENABLED=false`, `COPILOT_CALENDAR_AUTO_SYNC_ENABLED=false`.
- GigaChat live calls только в отдельно согласованном количестве. Задать общий `COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT` и новый `COPILOT_LIVE_ACCEPTANCE_COMPLETION_COUNTER_PATH` по `docs/LIVE_ACCEPTANCE_TESTING.md`.
- Не очищать AIRequest/counter и не повторять completions для обхода лимита.

Официальный transport: [Yandex CalDAV sync](https://yandex.com/support/calendar/sync/sync-desktop.html). Только `https://caldav.yandex.ru`, principal `/principals/users/<login>/`, PROPFIND/REPORT. PUT/DELETE/MKCALENDAR и undocumented REST запрещены.

## 2. Безопасный ввод

Создать локальный ignored `.env.calendar-acceptance` с `chmod 600` через защищенный редактор. Не передавать secrets в чат/command line/Git:

```dotenv
COPILOT_ENVIRONMENT=development
COPILOT_DATABASE_URL=postgresql+asyncpg://copilot_test:<local-password>@127.0.0.1:55432/copilot_test
COPILOT_SESSION_COOKIE_SECURE=false
COPILOT_CREDENTIAL_ENCRYPTION_KEY=<local-test-fernet-key>
COPILOT_GIGACHAT_ENABLED=false
COPILOT_CALENDAR_AUTO_SYNC_ENABLED=false
COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT=<owner-approved-total>
COPILOT_LIVE_ACCEPTANCE_COMPLETION_COUNTER_PATH=<new-absolute-run-path>
YANDEX_CALENDAR_EMAIL=<technical-account@yandex.ru>
YANDEX_CALENDAR_APP_PASSWORD=<calendar-app-password>
```

`GIGACHAT_ENABLED=true`/completion limit включаются только на согласованный semantic-analysis этап. Не запускать production settings с live acceptance limit: Settings его отклоняет.

Перед provider test проверить trust без API call:

```bash
docker run --rm --entrypoint python copilot-api:local-check -c \
  "import ssl; from copilot_api.core.config import Settings; p=Settings().gigachat_ca_bundle; c=ssl.create_default_context(cafile=str(p)); print('TLS_VALIDATION_ENABLED', p)"
```

Если используется custom CA, проверить происхождение. Не отключать hostname/certificate validation.

## 3. Connect и independent verification

1. Войти technical user A и открыть «Интеграции».
2. Ввести technical email и Calendar app password в форму календаря.
3. Connect должен сохранить Fernet ciphertext без CalDAV call и вернуть `NOT_CONFIGURED + credentials_configured=true`.
4. Нажать «Проверить CalDAV».

Ожидается `CONNECTED`, список именно synthetic calendars. Verification использует только PROPFIND discovery, не читает VEVENT content, не создает AIRequest и не расходует completion counter. Неверный app password → безопасный 502; timeout/network → 503/DEGRADED без secret leakage.

## 4. Selection и ручная sync

1. Выбрать только первый synthetic calendar, сохранить selection.
2. Проверить, что второй calendar не синхронизируется.
3. Выполнить ручную sync.

Ожидается:

- Импорт только выбранного calendar и configured window;
- TZID корректно конвертируется в UTC, UI показывает исходный timezone;
- all-day не сдвигает дату;
- recurring occurrences, EXDATE и moved exception корректны;
- conflicts/daily load/schedule summary вычислены без AI;
- `source_id` открывает internal source без выдуманной Yandex web link;
- PostgreSQL содержит encrypted credentials, но не plaintext password;
- user B не видит calendars/events/sources user A.

Повторная sync: нет duplicates/updates/AI calls при неизменных ETag/content hash. Изменение одного event: только один updated event и максимум один новый analysis. Удаленный resource и CANCELLED occurrence исчезают без удаления незатронутых events.

## 5. Semantic AI analysis

После отдельного разрешения включить GigaChat с agreed daily budget и persistent total limit.

Проверить для новых/измененных synthetic meetings:

- score/important meeting;
- AI summary, importance reason и preparation next_step;
- общий Dashboard содержит mail + calendar с общей priority/source filters;
- unchanged events не вызывают provider;
- budget exhaustion → 429 до provider; counter/AIRequest не очищать.

Зафиксировать только counts/status/model/schema, не содержимое реальных ответов или событий.

## 6. Automatic sync

Изначально `enabled=false`, `active=false`. После успешного manual acceptance владелец отдельно разрешает scheduler test:

- `COPILOT_CALENDAR_AUTO_SYNC_ENABLED=true` только в isolated local env;
- проверить configured interval, max 2 concurrent, retry/backoff после temporary error;
- manual+auto и два backend instances не создают duplicates;
- revoke исключает candidate;
- restart восстанавливает sync по PostgreSQL state/tokens;
- остановить scheduler после проверки.

Production scheduler не включать в RC4 по умолчанию.

## 7. Revoke и завершение

1. Отключить integration через UI.
2. Проверить удаление ciphertext, `NOT_CONFIGURED + credentials_configured=false`, отсутствие scheduler candidate.
3. Импортированные events сохраняются согласно contract; secrets отсутствуют в logs/API.
4. Отключить live GigaChat, остановить backend/frontend/PostgreSQL, удалить local env с secrets.
5. Отозвать Calendar app password в Yandex ID.
6. Сохранить только sanitized LIVE/MOCK/FAIL/NOT TESTED report. Mock evidence не называть live PASS.
