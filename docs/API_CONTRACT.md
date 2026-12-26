# Фактический API contract backend/frontend

## 26.12.2026 · Доступ и аудит

`GET /api/v1/settings` дополнен полями `current_user`, `last_sync` и метаданными модуля `checked_at`, `usable`, `check`, `resource_hint`. Это оценка конфигурации, не проверка пароля. `events[].actor` может быть null для автоматического события и чужой организации. `foreign` обозначает другую организацию. Ошибки подключения и изменения настроек содержат только нормализованное имя действия, код модуля и HTTP-статус. Внешние тексты ошибок не записываются.

`403 module_disabled` означает запрет модуля. `csrf_rejected` и `forbidden` остаются отдельными кодами. В подготовленном режиме чтения `PUT /api/v1/settings` с `action=pause`, `key=mail_auto` или `calendar_auto`, `enabled=false` требует `confirmed=true` для личного разрешения фоновой синхронизации. Задачи проверяют это разрешение независимо от роли. Схема БД неизменна.

## 25.12.2026 · Время пользователя

- `GET /api/v1/settings` возвращает список `connected` действующих подключений владельца. `preferences.timezone` содержит IANA ID. `PUT /api/v1/settings` с `action=profile` принимает его в `value`. Поля `start`, `end` остаются целыми часами 0–23. `start_minute` и `end_minute` по умолчанию 0, допустимы 0–59. `weekdays` содержит от 1 до 7 уникальных чисел 0–6, понедельник равен 0. Пропуск списка при обновлении профиля сохраняет предыдущий выбор или устанавливает пн–пт. Неверный интервал, день или пояс даёт 422.
- Для `organization`, `profile` и `credential` можно передать `step` вместе со значением. Запись прогресса мастера 0–11 разрешена только системному администратору и входит в ту же транзакцию. 11 означает завершение.
- В `calendar/planner/options` и `preview` для интервала применяются `work_start`, `work_end`, `start_minute`, `end_minute`, `weekdays`. При пропуске границ используются данные владельца. При передаче часа без минут подразумевается целый час. Для точного слота передаётся момент со смещением. `confirm` по-прежнему требует подтверждения и версии.
- Список `notifications/capabilities.timezones` расширен до доступных поясов IANA. Хранятся идентификаторы. Подпись с UTC относится к моменту отображения. Правила исполнения описаны в USER_GUIDE.md.

## Управляемые профили · 24.12.2026

Префикс `/api/v1`. Изменения требуют существующей сессионной cookie и разрешённого Origin. Поля identity берутся из сессии. У POST /auth/login появилось необязательное setup_pending для первого входа системного администратора.

| Метод и путь | Доступ и данные |
|---|---|
| GET /settings | Свои preferences, role, organization, sessions, доступные modules, events. Состав members, providers, choices, credentials и test_available ограничен ролью. В credentials только имена провайдеров |
| GET /settings/resources | Только system. host либо null, api_cgroup, queues, postgres, qdrant, настройки моделей и резервы |
| PUT /settings | Изменение по action, ответ `{"ok":true}`. Неизвестные поля запрещены. Схема Change в routers/settings.py |

* Личные действия — profile (value часовой пояс, start 0–22 и end 1–23), consent (enabled и confirmed), pause (key, enabled), password (current и password), revoke (все другие сессии).
* Администратор организации — organization (value), create (value email и password), access (target UUID и enabled). Участники только своей организации. Назначение role (target и value user или organization) только system.
* Только system — wizard (step 0–11), toggle (key и enabled), provider (key, value), credential (key, enabled, password при сохранении), probe (key gigachat). Изменения провайдера, внешнее разрешение, предупреждение о ресурсах, секреты и тест требуют confirmed. Повторный тест блокируется до следующих суток.
* Коды 401, 403, 409, 422, 429 и 503 соответствуют отсутствию сессии, запрету, конфликту, некорректному запросу, лимиту и недоступности. Не повторяйте платный запрос автоматически.
* Согласие на обработку аудио проверяется по consent_text_version из GET /meetings/capabilities и совпадению провайдера при выдаче работы. Для SpeechKit версия имеет отдельный суффикс.

## Уточнение от 22.12.2026

Схемы и маршруты не изменены. В GET /api/v1/system/services поле problem может сообщить о состоянии накопительных журналов oauth, completions и embeddings. Проверка не расходует попытки и не подтверждает доступ поставщика. POST /api/v1/assistant/chat исключает предыдущий ответ из контекста, если какой-либо цитируемый фрагмент изменился или отсутствует в текущей выборке. Изменение одного score не исключает ответ.

Клиент использует существующие source_id, source_type и segment_id в поиске и цитатах. Для transcript_segment поле segment_id идентифицирует фрагмент, для meeting_action_item и meeting_decision — пункт протокола. Соответствующие адреса имеют вид /meetings/{source_id}#segment-{segment_id} или /meetings/{source_id}#item-{segment_id}. Если идентификатор отсутствует, клиент открывает запись целиком. Фрагмент URL не участвует в авторизации API.

В профиле LOCAL_SPEECH существующий GET /api/v1/meetings/capabilities сообщает provider=faster_whisper, mock_transcription=false и minutes_extractor=none. После READY клиент читает /meetings/recordings/{id}/transcript. Отсутствие протокола с ответом 409 на GET /meetings/recordings/{id}/minutes не мешает показу текста. Кнопка повторного анализа скрыта при none. Новых полей и миграций нет.

## Дополнения к v1 · Issue #15 · 18.12.2026

Все пути относительно /api/v1. Нужна активная сессия. Организация и владелец определяются на сервере. Сохраняются проверки Origin для изменений. В production тестовый /analysis/run закрыт. Публичных входящих webhook нет.

| Метод и путь | Вход и результат |
|---|---|
| GET /system/services | Массив name, mode, setup, last_success и problem. Последние два могут отсутствовать по смыслу (null). Возвращаются безопасные сведения о конфигурации и доступные отметки успеха для владельца. Вызовов провайдера нет. |
| GET /integrations/yandex/folders | Список разрешённых администратором имён. Запрос не обращается к ящику. |
| POST /integrations/yandex/connect | К прежним полям добавлены folders (до 10, непустой список имеет приоритет над folder) и initial_days (1–365, необязательно). В /integrations добавлено folders. /verify проверяет выбранные папки, /sync ведёт курсоры независимо. Для совместимости last_uid и uid_validity остаются скалярными. |
| PUT /dashboard/sources/{source_id} | Оба поля обязательны. hidden принимает bool, manual_score принимает целое 0–100 или null для сброса. 204, 404 для недоступного источника, 422 при ошибке полей. GET /dashboard возвращает также скрытые записи, эффективный score и оба поля. |
| POST /calendar/planner/intent | text длиной 2–1000 и zone (IANA). Возвращает title, duration в минутах, first и last в формате YYYY-MM-DD. 429 при исчерпании лимита, 503 при недоступном AI. |
| POST /calendar/planner/options | Поля результата intent и zone. Интервал до 31 дня включительно, длительность 15–240 минут, buffer 0–60 по умолчанию 10. work_start и work_end по умолчанию 9 и 18. Ответ содержит options (до 12 моментов начала, шаг 15 минут), calendars, synced, write. |
| POST /calendar/planner/preview | Дополнительно start с UTC-смещением и calendar_id. Выбранный вариант проходит проверку и получает непрозрачную version со сроком 600 секунд. |
| POST /calendar/planner/confirm | Только confirmed=true и version. Проверяются владелец, подключение, состав календарей, разрешение на запись и актуальная занятость. UID детерминирован для варианта, перед условным PUT и после него выполняется сверка. Ответ uid и invitations_sent=false. 403 при отключённой записи, 409 при конфликте или устаревшем варианте, 502 при неподтверждённом результате CalDAV. |
| POST /meetings/recordings/{id}/minutes/items/{item_id}/{verdict} | Новые действия complete и restore для подтверждённого поручения. В MinutesView добавлено поле completed у пункта. |
| POST /meetings/recordings/{id}/minutes/regenerate | Пересоставляет протокол по сохранённой расшифровке READY. Требует настроенный анализатор и доступный лимит. При сбое исходная расшифровка сохраняется. |

Команды Bot API /import_on и /import_off меняют разрешение конкретного чата активной привязки. Импортированные сообщения имеют source_type=telegram. Комбинация организации, владельца, chat_id и message_id определяет один источник. Разрешение импорта и настройки доставки независимы.

Версия аудита: 15.12.2026, база `integration/kimi/rc6-rc8` (RC4+RC5+RC6+RC7+RC8 persistence).

Источники: FastAPI routers и Pydantic schemas в `backend/src/copilot_api/`, клиент `frontend/src/lib/api.ts`. Этот документ описывает **существующий** контракт, а не желаемый дизайн. До согласованного изменения frontend не должен ожидать дополнительные поля.

## 1. Общие правила

- API prefix: `/api/v1`; health endpoints находятся вне prefix.
- Development и production используют same-origin `/api`; `VITE_API_BASE_URL` по умолчанию пустой.
- JSON request/response, кроме `204 No Content`.
- Browser client отправляет `credentials: include`, `Accept: application/json` и `X-Request-ID`.
- Для JSON POST обязателен `Content-Type: application/json`.
- UUID передаются строками; даты — ISO 8601 с timezone; `source_url` — HTTP(S) URL или `null`.
- Входной `X-Request-ID` принимается при полном совпадении с `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`, иначе генерируется UUID. Response содержит `X-Request-ID`.

### CSRF и CORS

Каждый `POST`, `PUT`, `PATCH`, `DELETE` к `/api/*` требует header `Origin`, точно входящий в `COPILOT_ALLOWED_ORIGINS`. Иначе — `403 csrf_rejected` до handler. Это относится и к login/logout.

CORS разрешает credentials, methods `GET`, `POST`, `PUT`, `DELETE`, headers `Content-Type`, `X-Request-ID`; wildcard origin не используется.

### Session cookie

После login сервер ставит cookie (default name `copilot_session`):

- `Path=/`, `HttpOnly`, `SameSite=lax`;
- `Secure` по умолчанию и обязательно в production;
- `Max-Age` и `Expires` из session TTL (default 480 минут);
- session token не возвращается в JSON и хранится в БД только как SHA-256 hash.

`POST /auth/logout` не требует действительной session: очищает cookie и удаляет server session, если token существует.

## 2. Общий error response

Обычные HTTP/validation/internal errors:

```json
{
  "error": {
    "code": "unauthorized",
    "message": "Authentication required.",
    "request_id": "01fc4e65-...",
    "details": [
      {"field": "body.email", "message": "Field required", "type": "missing"}
    ]
  }
}
```

`details` присутствует в основном при `422`; в других ошибках обычно omitted. Текст `message` показывается текущим frontend как есть, поэтому локализацию следует менять согласованно.

| HTTP | `error.code` |
|---|---|
| 400 | `bad_request` |
| 401 | `unauthorized` |
| 403 | `forbidden`; CSRF middleware использует `csrf_rejected` |
| 404 | `not_found` |
| 405 | `method_not_allowed` |
| 409 | `conflict` |
| 422 | `validation_error` |
| 429 | `rate_limit_exceeded` |
| 500 | `internal_error` |
| 503 | `service_unavailable` |
| другие, включая 502 | `http_error` |

Исключение: failed `/readyz` возвращает readiness body со status `not_ready`, а не общий error envelope.

## 3. Скалярные типы и enums

```text
DataOrigin       = "DEMO" | "LIVE"
IntegrationState = "NOT_CONFIGURED" | "CONNECTED" | "DEGRADED" | "ERROR"
```

Все response models Dashboard имеют `extra="forbid"` при валидации внутри backend; это не означает versioning policy для будущих additive response fields.

## 4. Общие response objects

### Principal

```json
{
  "user_id": "22222222-2222-4222-8222-222222222222",
  "organization_id": "11111111-1111-4111-8111-111111111111",
  "organization_slug": "demo",
  "email": "demo@example.test"
}
```

Все UUID обязательны; `organization_slug` и `email` — строки.

### AttentionItem

```json
{
  "item_id": "<analysis-uuid>",
  "tenant_id": "<organization-uuid>",
  "owner_id": "<user-uuid>",
  "source_id": "<source-uuid>",
  "source_type": "yandex_email",
  "source_title": "Тема исходного сообщения",
  "score": 82,
  "summary": "Краткое описание",
  "importance_reason": "Почему важно",
  "next_step": "Предлагаемое действие",
  "source_timestamp": "2026-11-25T12:00:00Z",
  "data_origin": "LIVE"
}
```

- `score`: integer 0–100;
- `summary`, `importance_reason`, `next_step`: non-empty strings;
- `item_id` — ID AnalysisResult, не SourceMessage.
- `source_type` — additive поле, совпадает с `SourceDetail.source_type`;
- `source_title` — additive поле, совпадает с `SourceDetail.title` без передачи `content`;
- оба вычисляются существующим AnalysisResult↔SourceMessage join без N+1. TypeScript fallback допускает их отсутствие в старых responses.

### IntegrationStatus

```json
{
  "integration_id": "<connection-uuid>",
  "provider": "yandex_email",
  "status": "NOT_CONFIGURED",
  "last_sync_at": null,
  "detail": "Yandex Mail credentials saved; IMAP verification has not completed.",
  "data_origin": "LIVE",
  "credentials_configured": true
}
```

`detail` non-empty и содержит только безопасный текст без email/credentials. `last_sync_at` nullable и содержит время только последней **успешной** синхронизации; ошибки его не изменяют. Ответ может содержать folders с именами выбранных папок. Email аккаунта, cursor, password, progress и next scheduled sync исключены.

`credentials_configured` — additive boolean, вычисляемый по наличию Fernet ciphertext владельца без дополнительного N+1 query. Для providers без credentials — `false`. Старый frontend может игнорировать поле.

Семантика Yandex:

- `NOT_CONFIGURED + credentials_configured=false`: revoked или credentials отсутствуют;
- `NOT_CONFIGURED + credentials_configured=true`: credentials сохранены, но IMAP verification еще не прошла;
- `CONNECTED`: IMAP credentials подтверждены; это не утверждает, что хотя бы одна sync завершилась успешно;
- `ERROR`: IMAP authentication failure, требуется новый app password/reconnect;
- `DEGRADED`: временная IMAP/network/credential-storage ошибка, можно повторить позже.

AI/provider/budget failures не переводят mailbox в `ERROR` или `DEGRADED`. `last_sync_at` не меняется при connect verification или failed sync и сбрасывается при replace/revoke вместе с cursor.

### SourceDetail

```json
{
  "source_id": "<source-uuid>",
  "tenant_id": "<organization-uuid>",
  "owner_id": "<user-uuid>",
  "external_id": "42:17",
  "source_type": "yandex_email",
  "title": "Тема сообщения",
  "content": "Plain-text содержимое",
  "source_timestamp": "2026-11-26T10:17:00Z",
  "source_url": null,
  "data_origin": "LIVE"
}
```

`external_id`, `source_type`, `title`, `content` non-empty. Для текущего Yandex adapter `source_url` всегда `null`; synthetic source может содержать URL.

### Digest

```json
{
  "digest_id": "<deterministic-owner-digest-uuid>",
  "generated_at": "2026-12-07T10:00:00Z",
  "attention_items": ["<AttentionItem objects>"],
  "integrations": ["<IntegrationStatus objects>"],
  "data_origin": "LIVE"
}
```

`attention_items` и `integrations` — массивы объектов, не строки. Pagination отсутствует. Items сортируются score DESC, затем analysis created_at DESC. `data_origin=DEMO`, только если есть хотя бы один origin и все они DEMO; иначе LIVE, включая полностью пустой digest.

## 5. Health endpoints

### `GET /healthz`

Public, 200:

```json
{"status":"ok"}
```

### `GET /readyz`

Public. PostgreSQL mode выполняет `SELECT 1`. При `COPILOT_SEMANTIC_ENABLED=true` также проверяется semantic store; Qdrant подтверждает collection и model metadata, in-memory demo store не делает сетевых вызовов.

200:

```json
{"status":"ready","checks":{"application":"ok","database":"ok","semantic":"ok"}}
```

`semantic="disabled"` при выключенном semantic mode. DEMO mode использует `database="disabled"`. DB или semantic failure: **503**, соответствующее поле `error` и status `not_ready`:

```json
{"status":"not_ready","checks":{"application":"ok","database":"error","semantic":"disabled"}}
```

## 6. Auth endpoints

### `POST /api/v1/auth/login`

Public, но требует разрешенный `Origin`. Request:

```json
{
  "organization_slug": "demo",
  "email": "demo@example.test",
  "password": "<password>"
}
```

- `organization_slug`: 1–100 chars;
- `email`: string 3–320 chars, не Pydantic `EmailStr`;
- `password`: обязательная строка, SecretStr только скрывает repr/logging.

200 — `Principal` + Set-Cookie. 401 `Invalid credentials.`; 429 `Too many login attempts.`; 403 CSRF; 422 validation. Rate limit — per-client-IP in-memory sliding window, default 5 попыток/60 секунд.

### `POST /api/v1/auth/logout`

Body отсутствует. 204, cookie очищается. 403 при недопустимом Origin; DB/internal failures могут дать 500.

### `GET /api/v1/auth/me`

Session required. 200 — `Principal`; 401 `Authentication required.`

## 7. Dashboard endpoints

Все требуют session; tenant/owner берутся только из principal.

### `GET /api/v1/dashboard`

200 — `Digest`; 401 без/с недействительной session.

### `GET /api/v1/integrations`

200 — массив `IntegrationStatus`, сортировка provider ASC; 401. Отдельный endpoint существует, хотя Dashboard также содержит integrations.

### `GET /api/v1/sources/{source_id}`

`source_id` — UUID path parameter.

200 — `SourceDetail` только текущего organization/owner; 401; 404 `Source not found.` также для чужого/несуществующего source; 422 для malformed UUID.

## 8. Synthetic AI workflow

### `POST /api/v1/analysis/run`

Session + PostgreSQL mode + enabled LIVE provider. Request `SyntheticAnalysisRequest`:

```json
{
  "source_id": "<client-generated-uuid>",
  "external_id": "workflow-event-001",
  "source_type": "synthetic",
  "title": "Synthetic workflow message",
  "content": "Synthetic message for analysis",
  "source_timestamp": "2026-11-25T12:00:00Z",
  "source_url": null
}
```

Ограничения:

- `external_id`: 1–512; `source_type`: 1–100; `title`: 1–1000;
- `content`: min 1; timezone-aware timestamp;
- `source_url`: valid HTTP(S) URL/null, optional;
- extra request fields запрещены;
- `tenant_id`, `owner_id`, `data_origin` в request отсутствуют и не принимаются.

200 `AnalysisWorkflowResponse`:

```json
{
  "source": {"<SourceDetail>": "source.data_origin=DEMO"},
  "analysis": {"<AttentionItem>": "analysis.data_origin=LIVE"},
  "idempotent_replay": false
}
```

Повтор source с существующим analysis не вызывает provider и возвращает `idempotent_replay=true`.

Statuses: 401; 403 CSRF; 422; 429 `Analysis request limit exceeded.`; 503 `LIVE AI is disabled.`, `Analysis workflow requires PostgreSQL.` или `Analysis provider could not produce a validated result.` Provider/validation errors не создают DEMO analysis.

## 9. Yandex Mail endpoints

Session required для всех. Provider name — `yandex_email`. Folder allowlist по умолчанию содержит только `INBOX`.

### `POST /api/v1/integrations/yandex/connect`

Request:

```json
{
  "email": "technical-account@yandex.ru",
  "password": "<application-password>",
  "folder": "INBOX"
}
```

- `email`: string 3–320;
- `password`: обязательная строка;
- `folder`: optional, default `INBOX`.

200:

```json
{"integration":{"<IntegrationStatus>":"..."}}
```

Успешный connect сохраняет Fernet ciphertext, сбрасывает cursor и возвращает `status=NOT_CONFIGURED`, `credentials_configured=true`, `last_sync_at=null` и `detail="Yandex Mail credentials saved; IMAP verification has not completed."`. **IMAP login при connect не выполняется**, поэтому latency/семантика существующего frontend сохраняется. Для независимой проверки используется `POST .../verify` или sync.

Повторный connect/replace обновляет account/ciphertext, сбрасывает cursor и `last_sync_at`, удаляет устаревший detail предыдущего sync/revoke и снова требует verification. Revoke очищает account/ciphertext; повторный connect создает новый ciphertext.

400 `Yandex Mail configuration is invalid.` для disallowed folder, cipher/configuration errors; 401; 403; 422; возможен 500 при необработанной DB/internal error.

### `POST /api/v1/integrations/yandex/verify`

Additive endpoint независимой проверки credentials. Request body отсутствует. Endpoint **не зависит от GigaChat**, не создает AIRequest и не расходует AI budget.

Выполняются только IMAP login и `SELECT allowed_folder readonly=True`; `UID SEARCH/FETCH`, subject/content и другие данные писем не запрашиваются. Cursor и `last_sync_at` не изменяются.

200 — `YandexConnectResponse` с `IntegrationStatus`: при успехе `status=CONNECTED`, `credentials_configured=true`; прежнее `last_sync_at` сохраняется. Если успешной sync еще не было, detail указывает это отдельно от результата проверки credentials.

Errors:

- 401; 403 CSRF;
- 429 `Too many credential verification attempts.` — per-owner in-memory sliding window, default 5 attempts/60 seconds (`COPILOT_YANDEX_VERIFY_RATE_LIMIT_ATTEMPTS`);
- 502 `Mailbox authentication failed.`; connection получает `status=ERROR`, безопасный detail, прежний `last_sync_at` сохраняется;
- 503 `Mailbox verification failed.` для not connected/revoked, IMAP/network и credential-storage errors; временные ошибки получают `status=DEGRADED`.

### `GET /api/v1/integrations/yandex/scheduler`

Session required, read-only, GigaChat/IMAP не вызываются. Возвращает additive `YandexSchedulerStatus`:

```json
{
  "enabled": false,
  "active": false,
  "interval_seconds": 300,
  "max_concurrent_syncs": 2
}
```

- `enabled` — значение `COPILOT_YANDEX_AUTO_SYNC_ENABLED`;
- `active` — enabled + GigaChat enabled + PostgreSQL mode;
- `interval_seconds` — интервал scheduler;
- `max_concurrent_syncs` — ограничение concurrent batches на backend instance.

Default production — `enabled=false`, `active=false`. HTTP errors: 401; остальные config/secret fields не раскрываются.

### `POST /api/v1/integrations/yandex/sync`

Request body и query parameters отсутствуют. Backend использует текущий cursor и batch limit 50.

200 `YandexSyncResponse`:

```json
{
  "connection_id": "<connection-uuid>",
  "imported_messages": 2,
  "analyzed_messages": 2,
  "last_uid": 17,
  "uid_validity": "42"
}
```

- `imported_messages`: новые SourceMessage в этом вызове;
- `analyzed_messages`: новые анализы, не idempotent replays;
- response не содержит Digest/AttentionItems; после успеха frontend вызывает `GET /api/v1/dashboard`.

Statuses:

- 401; 403 CSRF;
- 429 `Analysis request limit exceeded.`;
- 502 `Mailbox authentication failed.`;
- 503 `Mailbox synchronization failed.` для not connected/revoked, IMAP/network и credential errors;
- 503 `LIVE AI is disabled.`;
- 503 `Analysis provider could not produce a validated result.` для `GigaChatError` и `AnalysisWorkflowError`;
- 500 `Internal server error.` только для необработанных internal/DB failures с общим error envelope.

Успешный IMAP fetch отмечает credentials как `CONNECTED` до AI-обработки, но не меняет `last_sync_at`. Только полностью успешный sync обновляет `last_sync_at`, detail и cursor UIDVALIDITY:last_uid. IMAP auth failure сохраняет `ERROR`, временная IMAP/network ошибка — `DEGRADED`; оба сохраняют прежний `last_sync_at` и cursor. AI/provider/budget/save failures не меняют mailbox `ERROR`/`DEGRADED` и не подменяют время последнего успешного sync.

Cursor продвигается только после успешной обработки каждого сообщения; при provider/budget/save failure он остается на последнем успешном UID. Connect/verify/sync/revoke одного organization/owner сериализуются PostgreSQL advisory lock, поэтому revoke не может завершиться перед параллельной verification и оставить ложный `CONNECTED`. Повтор без новых сообщений возвращает нулевые счетчики и не вызывает AI для существующих анализов.

### `DELETE /api/v1/integrations/yandex`

Body отсутствует. 204; идемпотентно удаляет ciphertext и provider account, сбрасывает cursor/last_sync и возвращает `NOT_CONFIGURED + credentials_configured=false`. Импортированные SourceMessage/AnalysisResult не удаляются. 401; 403; 503 `Credential storage is unavailable.`

## 10. Yandex Calendar endpoints — RC4

Session required для всех. Provider name — `yandex_calendar`. Проверка и синхронизация используют только CalDAV PROPFIND/REPORT. Создание вынесено в /calendar/planner/confirm (Issue #15). Contract/dependencies зафиксированы в Issue #6.

### `POST /api/v1/integrations/calendar/yandex/connect`

Request: `{ "email": "technical-account@yandex.ru", "password": "<calendar-app-password>" }`. Password не сохраняется plaintext и не возвращается.

200: `{ "integration": <IntegrationStatus> }`. Connect сохраняет Fernet credentials и возвращает `NOT_CONFIGURED + credentials_configured=true`, без external CalDAV call. Replace того же account сохраняет события/sync state; смена account удаляет старые calendar events/sources. Revoke сбрасывает selection/tokens, но сохраняет уже импортированные events.

400 `Yandex Calendar configuration is invalid.`; 401; 403; 422.

### `POST /api/v1/integrations/calendar/yandex/verify`

Body отсутствует. Выполняет только PROPFIND principal/home discovery и список календарей, без VEVENT content и AI budget. Discovery не продвигает sync tokens.

200: `YandexCalendarConnectResponse`, `CONNECTED + credentials_configured=true`. 429 `Too many calendar verification attempts.`; 502 `Calendar authentication failed.`; 503 `Calendar verification failed.`; 401/403.

### `GET /api/v1/integrations/calendar/yandex/calendars`

Возвращает локальный discovered cache, без external call:

```json
{
  "calendars": [
    {"calendar_id": "<stable-opaque-id>", "name": "Рабочий", "color": "#00AAFF", "selected": true}
  ]
}
```

### `PUT /api/v1/integrations/calendar/yandex/selection`

Request `{ "calendar_ids": ["<stable-opaque-id>"] }`; пустой список приостанавливает sync. Unknown IDs → 400. Response — `CalendarListResponse`. 401/403/422.

### `POST /api/v1/integrations/calendar/yandex/sync`

Body отсутствует. Выполняет manual sync выбранных календарей в configured window (default -7/+60 дней). 200:

```json
{
  "connection_id": "<connection-uuid>",
  "imported_events": 2,
  "updated_events": 1,
  "deleted_events": 0,
  "analyzed_events": 0,
  "range_start": "2026-12-03T00:00:00Z",
  "range_end": "2027-02-08T00:00:00Z"
}
```

`analyzed_events` — число новых анализов только для новых/измененных events; 0 при disabled AI или unchanged events. Per-owner AI budget и persistent live acceptance limiter сохраняются. Per-owner advisory lock сериализует manual/scheduler operations. Sync tokens коммитятся per-calendar только после обработки. Полностью успешная sync обновляет `last_sync_at`.

429 `Calendar request limit exceeded.`; 502 `Calendar authentication failed.`; 503 `Calendar synchronization failed.` для not connected/no selection/network/credential errors; 401/403.

### `DELETE /api/v1/integrations/calendar/yandex`

204. Удаляет ciphertext, сбрасывает account/selection/tokens/last_sync и останавливает scheduler candidates. Импортированные events сохраняются. 401/403; 503 `Credential storage is unavailable.`

### `GET /api/v1/integrations/calendar/yandex/scheduler`

```json
{"enabled": false, "active": false, "interval_seconds": 300, "max_concurrent_syncs": 2}
```

Default production `COPILOT_CALENDAR_AUTO_SYNC_ENABLED=false`. Endpoint не вызывает CalDAV/GigaChat. 401.

### `GET /api/v1/calendar/events?start=<ISO-8601>&end=<ISO-8601>`

Читает только PostgreSQL текущего tenant/owner, без external call. Возвращает:

```json
{
  "events": [
    {
      "event_id": "<uuid>",
      "calendar_id": "<stable-opaque-id>",
      "uid": "<icalendar-uid>",
      "occurrence_id": "<uid>:<recurrence-id-or-master>",
      "summary": "Стратегическая сессия",
      "description": "...",
      "location": "...",
      "start_at": "2026-12-15T07:00:00Z",
      "end_at": "2026-12-15T08:00:00Z",
      "time_zone": "Europe/Moscow",
      "all_day": false,
      "status": "CONFIRMED",
      "conflict_event_ids": ["<event-uuid>"],
      "source_id": "<source-message-uuid>",
      "score": 88,
      "ai_summary": "Краткое AI-резюме встречи",
      "importance_reason": "Причина важности",
      "next_step": "Подготовить решение"
    }
  ],
  "daily_load": [{"date": "2026-12-15", "event_count": 2, "total_minutes": 120}],
  "schedule_summary": "Событий: 2; занято 120 мин.; конфликтов: 1; ближайших дедлайнов: 1.",
  "deadline_event_ids": ["<event-uuid>"]
}
```

Conflicts, daily minutes, schedule summary и deadline flags (keyword heuristic + 72h) вычисляются детерминированно без AI. `score`/`ai_summary`/`importance_reason`/`next_step` optional и появляются только при сохраненном AnalysisResult. `source_id` связывает event с существующим `GET /sources/{id}` и будущими RC5 notification payloads; external URL не выдумывается. 400 invalid range; 401.

## 11. Semantic search endpoints — RC6

Все routes требуют session principal и существующие CSRF/Origin checks. `COPILOT_SEMANTIC_ENABLED=false` по умолчанию; disabled route возвращает `503 Semantic search is disabled.` Organization/owner не принимаются в payload.

### `POST /api/v1/semantic/index`

Явный on-demand incremental/rebuild текущего пользователя. RC8 changes также используют durable PostgreSQL outbox; optional worker включается `COPILOT_SEMANTIC_INDEX_WORKER_ENABLED=true`. Request:

```json
{"mode":"incremental"}
```

`mode` — `incremental` или `rebuild`. Response 200:

```json
{
  "mode":"incremental",
  "source_documents":2,
  "indexed_documents":1,
  "deleted_vectors":0,
  "indexed_vectors":2,
  "embedding_fingerprint":"sha256-model-and-index-schema-fingerprint",
  "data_origin":"DEMO"
}
```

`source_documents` — число segments после нормализации/chunking; `indexed_documents` — new/changed embeddings; `deleted_vectors` — orphan/rebuild cleanup; `indexed_vectors` — итог после reconciliation. `embedding_fingerprint` связывает provider/model/revision/dimension/index schema; несовместимая collection требует новую collection и rebuild. Mock runtime явно возвращает DEMO. PostgreSQL outbox сохраняет jobs после restart; включение фоновой обработки управляется отдельным flag.

### `POST /api/v1/semantic/search`

Request:

```json
{"query":"срок согласования","source_types":["yandex_email"],"limit":5}
```

- `query`: 1–2000 non-blank chars;
- `source_types`: optional set до 8 values (`email`, `synthetic`, `yandex_email`, `yandex_calendar`, `transcript_segment`, `meeting_minutes`, `meeting_decision`, `meeting_action_item`);
- `limit`: 1–20, default 5.

Response 200:

```json
{
  "results":[{
    "source_id":"<source-uuid>",
    "source_type":"yandex_email",
    "title":"Согласование бюджета",
    "snippet":"Подготовить решение до пятницы.",
    "score":0.82,
    "source_timestamp":"2026-12-14T10:00:00Z",
    "source_url":null,
    "segment_id":null,
    "start_time":null,
    "end_time":null
  }],
  "data_origin":"DEMO"
}
```

Каждый hit повторно загружается из PostgreSQL с `organization_id + owner_id`; deleted/stale hash/unauthorized sources отбрасываются. `snippet` строится из свежего источника, не из Qdrant payload. Qdrant не является источником полномочий.

Embedding budget exhaustion → `429 Embedding request limit exceeded.` Provider/index failure → `503 Semantic provider is temporarily unavailable.` Validation — обычный 422 envelope.

## 12. AI assistant endpoint — RC7

`COPILOT_ASSISTANT_ENABLED=false` по умолчанию и требует semantic search. Все источники и история — untrusted data. Completion budget отдельный от embedding budget и использует существующий per-owner `AIRequest` ledger в PostgreSQL mode.

### `POST /api/v1/assistant/chat`

Request:

```json
{
  "question":"А какой срок?",
  "conversation_id":"<optional-conversation-uuid>",
  "source_types":["yandex_email"],
  "limit":5
}
```

`question` — 1–2000 non-blank chars; `limit` 1–8, default 5. Новый диалог создается при `conversation_id=null`; follow-up использует возвращенный UUID. Чужой/несуществующий диалог → `404 Conversation not found.`

Response 200:

```json
{
  "conversation_id":"<conversation-uuid>",
  "answer":"Срок — пятница.",
  "insufficient_context":false,
  "citations":[{
    "citation_id":"citation-1",
    "source_id":"<source-uuid>",
    "source_type":"yandex_email",
    "title":"Согласование бюджета",
    "snippet":"Согласовать до пятницы.",
    "score":0.82,
    "source_timestamp":"2026-12-14T10:00:00Z",
    "source_url":null,
    "segment_id":null,
    "start_time":null,
    "end_time":null
  }],
  "follow_up_question":null,
  "history_persisted":true,
  "data_origin":"DEMO"
}
```

Ответ собирается из structured claims, все citation IDs проверяются против fresh authorized candidate map. При insufficient context возвращается явное сообщение и пустой `citations`; unsupported/invented citation → безопасная 503, а не ответ с выдуманным источником. В PostgreSQL mode history хранится в `assistant_conversations`/`assistant_messages` с owner predicates, TTL и retention limits; `history_persisted=true`. Demo in-memory repository возвращает `false` и не сохраняет history после restart. Meeting citations сохраняют конкретный `source_type` документа и optional transcript timecodes.

Errors: 401 auth, 403 CSRF, 404 conversation, 422 validation, 429 embedding/assistant/provider budget, 503 disabled или ungrounded/provider failure.

### История диалогов

- `GET /api/v1/assistant/conversations?limit=20` — owner-scoped список summaries (`conversation_id`, `created_at`, `updated_at`, `message_count`, `preview`), limit 1–50.
- `GET /api/v1/assistant/conversations/{conversation_id}` — сохраненные messages с citations; чужой/несуществующий ID → 404.
- `DELETE /api/v1/assistant/conversations/{conversation_id}` — 204; чужой/несуществующий ID → 404.

В in-memory demo список доступен только внутри текущего процесса; в PostgreSQL mode история восстанавливается после restart. Удаление не затрагивает источники и semantic index.

### Уведомления о сроках и протоколах

`NotificationCategory` дополнен значениями `EMAIL_DEADLINE` и `MEETING_READY`; старые клиенты могут показывать неизвестное значение как строку. `EMAIL_DEADLINE` использует общий `deadlines_enabled`, создается из сохраненного `AnalysisResult.deadline_at` за 24 и 2 часа без AI call. Payload содержит analysis/source IDs, точный UTC deadline и offset; sender повторно проверяет актуальность и owner. `MEETING_READY` использует `meetings_enabled`, deduplicated по recording ID и transcript revision, а удаленная/неготовая встреча не отправляется. MINIMAL mode скрывает темы писем, цитаты сроков и названия встреч.

## 13. Текущее покрытие frontend

Typed client реализует auth/dashboard/source, `integrations`, Yandex `scheduler`, `connect`, `verify`, `sync` и `revoke`. Dashboard дополнительно читает `GET /api/v1/meetings/action-items?limit=12`: реальные proposed/confirmed поручения из RC8 PostgreSQL с owner isolation, сроками, ответственными, mock/review markers и ссылкой на встречу; rejected скрываются, AI не вызывается. UI использует `credentials_configured` для revoked/unverified fallback, добавляет независимую кнопку «Проверить подключение» и отображает server lifecycle states без парсинга `detail`. Отдельно отображаются automatic sync status/interval и `last_sync_at`.

`POST /verify` не вызывает AI из браузера или backend. `/analysis/run` остается backend-only synthetic workflow.

RC4 frontend реализует typed Calendar client и все endpoints §10. Отдельная страница `/calendar` показывает day/week, upcoming, search/calendar filters, conflicts, daily load, meeting details и optional AI fields. Integration UI поддерживает Calendar connect/verify/selection/sync/revoke/scheduler. Просмотр events не вызывает CalDAV; source_id ведет на существующий internal source. Secrets не сохраняются в browser storage.

RC6 `/search` предоставляет on-demand incremental/rebuild, source filters, DEMO/LIVE badges и internal source links. RC7 `/assistant` предоставляет suggested/follow-up questions, PostgreSQL history в non-demo mode, generation/error/insufficient states и citations с internal links. Meeting sources открываются через `/meetings/{recording_id}`, остальные — `/sources/{source_id}`. Browser не получает tenant/owner controls или integration secrets.

Для Claude RC5 notification integration фактические calendar fields/source_id и idempotency guidance зафиксированы в `docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md`. Live protocol — `docs/CALENDAR_LIVE_ACCEPTANCE.md`.

## 14. Порядок изменения контракта

1. Предложить exact request/response/error diff и совместимость второму разработчику до реализации.
2. После согласования обновить Pydantic schemas, TypeScript types/client, tests и этот документ в связанных MR.
3. Для additive response fields проверить старый клиент; для новых enum values — fallback UI.
4. Несовместимое удаление/переименование, изменение auth или tenant semantics требует явного решения владельца и отдельного migration plan.
5. После merge зафиксировать commit и результаты в `docs/HANDOFF.md` и, при изменении готовности, `docs/CURRENT_STATE.md`.
