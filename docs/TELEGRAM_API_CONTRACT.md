# RC5 Telegram и уведомления — API contract

Дата: 10.12.2026. Статус: **реализовано в ветках `feat/claude/rc5-*`, mock-tested**. Все endpoints под `/api/v1`, требуют server session cookie; mutating-запросы проходят существующий Origin/CSRF middleware. Tenant/owner берутся только из сессии. Ошибки — общий формат `{"error": {"code", "message", "request_id"}}`.

Изменения additive: существующие endpoints и schemas не меняются. После merge раздел переносится в общий `docs/API_CONTRACT.md` по согласованию с Kimi.

## 1. Привязка Telegram

### `GET /telegram/link` → 200 `TelegramLinkStatus`

```json
{
  "status": "NOT_LINKED",
  "transport": "mock",
  "bot_username": "copilot_demo_bot",
  "telegram_username": null,
  "telegram_user_hint": null,
  "requested_at": null,
  "pending_expires_at": null,
  "linked_at": null
}
```

- `status`: `NOT_LINKED | PENDING | ACTIVE`. Клиент обязан иметь fallback для неизвестных значений.
- `transport`: `disabled | mock | live`. `disabled` — сервер не настроен (нет bot token и не включен mock); создание токена вернет 503.
- `telegram_user_hint`: последние 4 цифры Telegram user id (`"•••4567"`); полный id не возвращается.
- `PENDING`: Telegram-пользователь отправил токен, требуется подтверждение владельцем до `pending_expires_at`.

### `POST /telegram/link-token` → 201

Тело пустое. Ответ показывается один раз и не сохраняется сервером в открытом виде:

```json
{
  "token": "Q2x…43 символа base64url",
  "deep_link": "https://t.me/copilot_demo_bot?start=Q2x…",
  "command": "/start Q2x…",
  "expires_at": "2026-12-10T10:10:00Z"
}
```

`deep_link = null`, если bot username неизвестен. Новый токен инвалидирует предыдущие неиспользованные токены владельца. Ошибки: `429 rate_limit_exceeded` (5 в минуту на владельца), `503 service_unavailable` (`Telegram integration is disabled.`).

### `POST /telegram/link/confirm` → 200 `TelegramLinkStatus`

Подтверждает pending-привязку. Предыдущая активная привязка этого владельца отзывается. Ошибки: `409 conflict` — `No pending Telegram link to confirm.` (нет или истекла).

### `POST /telegram/link/reject` → 200 `TelegramLinkStatus`

Отклоняет pending-привязку; активная привязка (если есть) сохраняется. Идемпотентно.

### `DELETE /telegram/link` → 204

Отзывает активную и pending-привязку, отменяет неотправленные уведомления (`CANCELLED`). Идемпотентно.

## 2. Настройки уведомлений

### `GET /notifications/settings` → 200 `NotificationSettings`

```json
{
  "urgent_enabled": true,
  "email_enabled": true,
  "meetings_enabled": true,
  "deadlines_enabled": true,
  "integration_errors_enabled": true,
  "morning_digest_enabled": false,
  "morning_digest_time": "08:30",
  "evening_summary_enabled": false,
  "evening_summary_time": "19:00",
  "timezone": "Europe/Moscow",
  "quiet_hours_enabled": false,
  "quiet_start": "22:00",
  "quiet_end": "08:00",
  "min_score": 60,
  "meeting_lead_minutes": 15,
  "content_mode": "MINIMAL",
  "muted_until": null
}
```

Если настройки еще не сохранялись, возвращаются значения по умолчанию (как выше).

### `PUT /notifications/settings` → 200 `NotificationSettings`

Тело — все поля выше, кроме `muted_until` (read-only, управляется `/notifications/mute`). Валидация (`422`):

- времена `HH:MM`, 00:00–23:59; `quiet_start != quiet_end` при `quiet_hours_enabled`;
- `timezone` — из `GET /notifications/capabilities`;
- `min_score` 0–100 (также для `IMPORTANT_MEETING`); `content_mode`: `MINIMAL | STANDARD | EXTENDED`.
- `meeting_lead_minutes` 5–240 (по умолчанию 15) — за сколько минут напоминать о встрече (этап 7, миграция `rc5_20261210_0002`).

### `POST /notifications/mute` → 200 `NotificationSettings`

```json
{"duration_minutes": 60}
```

1–10080 минут. `DELETE /notifications/mute` → 200 `NotificationSettings` (снимает mute).

### `GET /notifications/capabilities` → 200

```json
{
  "timezones": [{"id": "Europe/Moscow", "label": "Москва (UTC+3)"}],
  "categories": [
    {"category": "URGENT_EMAIL", "available": true, "reason": null},
    {"category": "MEETING", "available": false, "reason": "Яндекс Календарь не подключен."},
    {"category": "DEADLINE", "available": false, "reason": "Яндекс Календарь не подключен."}
  ],
  "test_delivery": true
}
```

Доступность календарных категорий (`IMPORTANT_MEETING`, `MEETING`, `SCHEDULE_CONFLICT`, `DEADLINE`) вычисляется для текущего пользователя: «Календарь RC4 еще не объединен с уведомлениями RC5.» (RC4 не в сборке), «Яндекс Календарь не подключен.», «Календарь временно недоступен.» или `available: true`.

`test_delivery = true`, когда разрешена тестовая отправка (есть активная привязка не требуется для флага; проверяется при вызове).

## 3. Доставка

### `GET /notifications/deliveries?limit=20` → 200

`limit` 1–100. Последние уведомления владельца, без текста сообщений и персональных данных:

```json
[
  {
    "notification_id": "uuid",
    "category": "URGENT_EMAIL",
    "status": "SENT",
    "attempts": 1,
    "created_at": "2026-12-10T09:00:00Z",
    "sent_at": "2026-12-10T09:00:02Z",
    "next_attempt_at": null,
    "last_error": null
  }
]
```

- `category`: `URGENT_EMAIL | IMPORTANT_EVENT | DEADLINE | IMPORTANT_MEETING | MEETING | SCHEDULE_CONFLICT | MORNING_DIGEST | EVENING_SUMMARY | INTEGRATION_ERROR | TEST`.
- `status`: `PENDING | DEFERRED | SENDING | RETRY | SENT | FAILED | CANCELLED | SKIPPED`.
- `last_error`: безопасный код `rate_limited | network | telegram_unavailable | forbidden | bad_request | not_linked | disabled_by_settings | source_changed | expired | unknown` или `null`. `source_changed` — событие календаря изменено/отменено до отправки; `expired` — событие уже началось.

### `POST /notifications/test` → 202

Ставит тестовое уведомление. В режиме `transport=mock` (не production) сразу отправляет его через mock transport и возвращает итоговый статус; в `live` его отправит worker.

```json
{"notification_id": "uuid", "status": "SENT"}
```

Ошибки: `409 conflict` — `Telegram is not linked.`; `429` — 3 в минуту; `503` — Telegram выключен.

## 4. Local demo (только `transport=mock` и `environment != production`; иначе 404)

### `POST /telegram/mock/start`

Имитирует сообщение `/start <token>` от synthetic Telegram-пользователя, чтобы проверить привязку без Telegram:

```json
{"token": "…", "telegram_user_id": 100000001, "username": "demo_user"}
```

→ 200 `{"reply": "текст ответа бота"}`. Привязка становится `PENDING` и требует подтверждения в веб-интерфейсе, как в live.

### `GET /telegram/mock/messages?limit=20` → 200

Сообщения, «отправленные» mock transport в чат текущего владельца:

```json
[{"message_id": 1, "text": "…", "sent_at": "2026-12-10T09:00:02Z"}]
```

## 5. Telegram-бот (команды)

Только личные чаты. Команды работают после активной привязки, кроме `/start` и `/help`.

| Команда | Действие |
|---|---|
| `/start <token>` | привязка (pending до подтверждения в вебе) |
| `/help` | справка |
| `/status` | состояние привязки, интеграций, календарных уведомлений, mute и режима содержимого |
| `/important` | до 5 событий с наибольшей оценкой ≥ `min_score` |
| `/summary` | детерминированная сводка: количество по важности, срочные, проблемы интеграций |
| `/today` | письма с анализом за сегодня, встречи сегодня, конфликты и дедлайны календаря (72 ч); без календаря — честная причина |
| `/settings` | текущие настройки + кнопки режима содержимого и категорий |
| `/mute` | кнопки: 1 ч, 4 ч, до утра, снять |
| `/unlink` | подтверждение кнопками, затем отзыв привязки |

Ответы подчиняются `content_mode`; полный текст писем не отправляется.
