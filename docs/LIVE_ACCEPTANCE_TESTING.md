# Live Acceptance Testing — GigaChat и Yandex Mail

Статус: **подготовлено, но не выполнялось**. Реальные API, платные запросы и VPS changes в рамках разработки не производились.

Документ предназначен владельцу проекта для отдельного controlled acceptance на staging. Не запускать шаги без явного разрешения на каждое из следующих действий: один standalone GigaChat completion, до двух completions при Yandex sync и read-only доступ к technical mailbox.

## 1. Жесткие ограничения

- Только technical GigaChat account и отдельный technical Yandex mailbox с искусственными письмами. Не использовать личные/рабочие письма.
- Максимум paid activity: **1 standalone synthetic completion + 2 Yandex analysis completions**. Третья sync-анализ попытка должна быть остановлена budget, а не выполнена.
- Не увеличивать `COPILOT_GIGACHAT_REQUESTS_PER_MINUTE` или `AI_DAILY_LIMIT` для получения дополнительных результатов.
- TLS certificate validation всегда включена. Не использовать `verify=False`, self-signed bypass или отключение hostname checks.
- Secrets задаются только через защищенный env/secret manager. Не вставлять их в Git, Issue, MR, shell history, screenshots или чат.
- Не сохранять содержимое писем, access tokens, cookies или приватные AI responses в протокол.
- Production auto sync по умолчанию выключен. Не включать scheduler во время acceptance.
- Не создавать release tag и не выполнять destructive DB restore.

## 2. Ожидаемый сценарий

1. OAuth GigaChat и один structured synthetic response.
2. Вход пользователя.
3. Connect Yandex и независимая IMAP verification без GigaChat/budget.
4. Синхронизация двух искусственных писем и два AI-анализа.
5. Сохранение в PostgreSQL и отображение Dashboard/source.
6. Повторная sync без дублей и без новых AI calls.
7. Третье письмо останавливается budget без третьего paid completion.
8. Revoke удаляет credentials и запрещает последующую sync.

Если любой шаг отличается, остановиться и перейти к диагностике; не повторять paid requests вслепую.

## 3. Подготовка

### 3.1. Разрешения и данные

Подготовить через защищенный канал:

- `COPILOT_GIGACHAT_CREDENTIALS`, подходящие `COPILOT_GIGACHAT_SCOPE` и `COPILOT_GIGACHAT_MODEL`;
- `YANDEX_EMAIL` и отдельный `YANDEX_APP_PASSWORD`;
- новую тестовую организацию/пользователя с уникальным паролем минимум 12 символов;
- три искусственных письма в INBOX с marker `<ACCEPTANCE_RUN_ID>`, без персональных/коммерческих данных;
- backup PostgreSQL и off-VPS copy перед изменением staging configuration.

Не включать marker реальных секретов в runbook output.

### 3.2. Окружение

Команды ниже выполняются владельцем на staging только после backup и разрешения:

```bash
cd /opt/copilot-staging/app
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml
docker compose --env-file /etc/copilot-staging/.env.production config --quiet
docker compose --env-file /etc/copilot-staging/.env.production ps
curl --fail https://mariandr.ru/healthz
curl --fail https://mariandr.ru/readyz
```

Ожидается `status=ok` и `database=ok`. Затем загрузить secrets в текущую защищенную shell-сессию, не печатая их:

```bash
set -a
source /etc/copilot-staging/.env.production
set +a
# YANDEX_EMAIL/YANDEX_APP_PASSWORD задаются отдельно в этой же защищенной сессии.
```

Если technical user еще не создан, создать его через защищенную env-сессию (не вставлять password в командную строку):

```bash
docker compose --env-file /etc/copilot-staging/.env.production run --rm \
  -e COPILOT_ADMIN_ORGANIZATION_SLUG \
  -e COPILOT_ADMIN_ORGANIZATION_NAME \
  -e COPILOT_ADMIN_EMAIL \
  -e COPILOT_ADMIN_PASSWORD \
  api python backend/scripts/create_initial_user.py
```

## 4. GigaChat OAuth, TLS и structured output

Установить `COPILOT_GIGACHAT_ENABLED=true`, `COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT=1` только в защищенной сессии и выполнить один smoke:

```bash
docker compose --env-file /etc/copilot-staging/.env.production run --rm \
  -e COPILOT_GIGACHAT_ENABLED=true \
  -e COPILOT_GIGACHAT_CREDENTIALS \
  -e COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT=1 \
  api python backend/scripts/gigachat_smoke.py --confirm-live
```

Ожидаемый результат:

- OAuth access token получен по HTTPS с system certificate validation;
- один completion возвращает валидированный Pydantic `AttentionItem`;
- `data_origin=LIVE`, `score=0..100`, заполнены `summary`, `importance_reason`, `next_step`;
- отсутствуют 401/429/5xx/timeout/malformed JSON/schema errors;
- stdout не содержит access token или Authorization headers. Не прикладывать фактический AI response в общий протокол.

Standalone smoke не создает `AIRequest` в PostgreSQL. Для sync budget используется отдельный technical owner.

## 5. Yandex read-only IMAP smoke

Выполнить только после разрешения владельца technical mailbox:

```bash
docker compose --env-file /etc/copilot-staging/.env.production run --rm \
  -e YANDEX_EMAIL \
  -e YANDEX_APP_PASSWORD \
  api python backend/scripts/yandex_imap_smoke.py --confirm-read-only --limit 1
```

Ожидается `Read-only IMAP smoke passed` с UIDVALIDITY и `message_count=1`. Subject/content/credentials не выводятся. TLS и `SELECT readonly=True` обязательны.

## 6. Вход, connect и независимая verification

В браузере staging:

1. Открыть `https://mariandr.ru/login` и войти technical user.
2. Открыть «Интеграции».
3. Указать `YANDEX_EMAIL`, app password и `INBOX`, нажать «Подключить».
4. Проверить `credentials_configured=true` в `GET /api/v1/integrations` при необходимости через browser devtools без записи секретов.
5. Нажать «Проверить подключение».

Ожидается `200` с `status=CONNECTED`, `credentials_configured=true`. При этом:

- GigaChat может быть выключен на этом шаге;
- IMAP verification выполняет login + read-only SELECT, но не UID SEARCH/FETCH и не читает письма;
- AIRequest/budget не создается;
- `last_sync_at` остается пустым;
- `sync_cursor` не изменяется.

Затем временно установить в защищенном `.env.production`:

```dotenv
GIGACHAT_ENABLED=true
AI_DAILY_LIMIT=2
```

Применить только API/frontend configuration без удаления volumes:

```bash
docker compose --env-file /etc/copilot-staging/.env.production up -d api frontend
curl --fail https://mariandr.ru/readyz
```

## 7. Синхронизация и AI-анализ двух писем

Убедиться, что в INBOX присутствуют два новых искусственных письма с текущим marker. Нажать «Синхронизировать сейчас».

Ожидается:

- `imported_messages=2`, `analyzed_messages=2`, возрастающий `last_uid`;
- две новые карточки на Dashboard с summary, importance reason и next step;
- source detail содержит искусственный текст; `source_url=null` допустим и не должен заменяться фиктивной ссылкой;
- `last_sync_at` соответствует только завершенной успешной sync;
- `status=CONNECTED`, `credentials_configured=true`.

Проверить только counts в PostgreSQL, без чтения содержимого:

```bash
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "SELECT count(*) AS yandex_sources FROM source_messages WHERE source_type='yandex_email';"
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "SELECT count(*) AS analyses FROM analysis_results WHERE data_origin='LIVE';"
docker compose --env-file /etc/copilot-staging/.env.production exec -T postgres \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "SELECT count(*) AS ai_requests FROM ai_requests;"
```

Для нового technical owner ожидаются 2 sources, 2 analyses и 2 AIRequest. Если есть предыдущие данные, сравнивать delta с baseline, а не удалять записи.

## 8. Повторная синхронизация без дублей

Повторно нажать «Синхронизировать сейчас» при неизменном INBOX.

Ожидается:

- `imported_messages=0`, `analyzed_messages=0`, тот же `last_uid`;
- Dashboard не содержит новых дубликатов;
- counts sources/analyses/AIRequest не увеличиваются;
- `last_sync_at` обновляется как время новой успешной пустой sync.

## 9. Проверка AI budget на третьем письме

Добавить третье искусственное письмо с текущим marker и снова нажать sync.

Ожидается `429 Analysis request limit exceeded.`:

- третий provider completion не выполняется и не оплачивается;
- третий source может быть сохранен для retry, но третий analysis отсутствует;
- cursor остается на UID второго успешно обработанного письма;
- `last_sync_at` не подменяется временем failed attempt;
- Dashboard не получает DEMO fallback.

Не увеличивать budget. На этом paid activity заканчивается.

## 10. Revoke и финальная проверка

Нажать «Отключить» и подтвердить.

Ожидается:

- `credentials_configured=false`, `status=NOT_CONFIGURED`, `last_sync_at=null`;
- ciphertext/provider account удалены из `integration_credentials`/`connections`;
- уже импортированные source/analysis остаются;
- последующая sync возвращает `503 Mailbox synchronization failed.` без IMAP/AI calls;
- UI предлагает подключение заново, а не ложный `CONNECTED`.

Проверить logs приватно, не копируя их в общий протокол:

```bash
docker compose --env-file /etc/copilot-staging/.env.production logs --tail=200 api
```

Убедиться в отсутствии app password, mailbox password, GigaChat credentials, access tokens, Fernet key и session cookies. Затем:

- удалить app password в Yandex ID;
- вернуть `GIGACHAT_ENABLED=false` в защищенном env и применить `up -d api frontend`;
- оставить automatic sync выключенной;
- создать финальный backup и сохранить off-VPS copy.

## 11. Диагностика безопасных ошибок

| Код/симптом | Вероятная причина | Безопасное действие |
|---|---|---|
| 401 | Истекла app session или неверный technical login | Повторить вход; не менять auth bypass |
| 403 `csrf_rejected` | Неверный allowed Origin | Проверить `COPILOT_ALLOWED_ORIGINS=https://mariandr.ru` |
| 429 login | Слишком много попыток login | Подождать rate-limit window; не увеличивать limit |
| 429 analysis | Достигнут per-minute/daily AI budget | Остановить paid calls; budget проверен |
| 500 | Необработанная DB/internal error | Проверить logs/request ID, не повторять paid call вслепую |
| 502 IMAP | Неверные app credentials или IMAP запрещен | Проверить app password и IMAP permission, затем replace credentials |
| 503 `LIVE AI is disabled.` | GigaChat выключен | Verification доступна отдельно; для sync включить только после разрешения |
| 503 provider | OAuth/completion/structured output failure | Проверить scope/model/JSON Schema и тип ошибки; не использовать DEMO fallback |
| 503 mailbox | Revoked/not configured/network/cipher | Проверить connection и временную доступность IMAP; статус должен быть DEGRADED |
| 503 verification | Revoked/network/cipher | Проверить credentials_configured и IMAP availability; GigaChat не требуется |

## 12. Критерий готовности к следующему релизу

Release candidate считается готовым только если:

- все шаги 4–10 прошли без unexpected errors;
- structured output совместим с выбранными model/scope;
- PostgreSQL/Dashboard подтверждают 2 analyses и 2 AIRequest, без третьего;
- repeat не создает дубликаты, revoke безопасен;
- mock и live acceptance задокументированы без секретов;
- текущий CI, migrations, Docker/Compose и backup/restore plan проверены;
- release tag и offline deployment получены отдельным решением владельца.
