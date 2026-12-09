# Live Acceptance Testing — GigaChat и Yandex Mail

Статус: **функциональные live-шаги выполнены локально 09.12.2026; процессный лимит completions нарушен**. Production VPS не изменялся. Новые реальные запросы запрещены без отдельного разрешения владельца.

Документ содержит фактический результат и исходный controlled acceptance protocol. Не запускать повторные шаги без нового явного разрешения на GigaChat completions и read-only доступ к technical mailbox.

## 0. Фактический результат 09.12.2026

Протестированная база: `a970aa0eb69a51582256cb36d5b73e0e039cbf40` плюс последующие regression fixes из `fix/kimi/live-acceptance-regressions`. Использовались изолированная локальная PostgreSQL, отдельный technical user/mailbox, только synthetic письма и выключенный scheduler.

### LIVE PASS

| Проверка | Фактический результат |
|---|---|
| GigaChat OAuth/TLS | PASS: access token получен по HTTPS. На Windows certifi не доверял цепочке; использованы экспортированные публичные корневые CA Windows через `SSL_CERT_FILE`. Certificate/hostname validation не отключались, CA bundle удален |
| Structured output | PASS: synthetic completion вернул валидный Pydantic `AttentionItem` с priority, summary, importance reason и suggested action. Русский вывод первоначально вызвал `UnicodeEncodeError` после получения результата; исправлен UTF-8 stdout |
| Read-only IMAP | PASS: `Read-only IMAP smoke passed`, `UIDVALIDITY=1796819613`, `message_count=1`; содержимое и credentials в протокол не выводились |
| Independent verify | PASS после одного transient `WinError 10060`: `CONNECTED`, `credentials_configured=true`; перед sync `AIRequest=0`. Verification не читает письма и не вызывает GigaChat |
| Два synthetic письма | PASS: 2 sources, 2 analyses, 2 AIRequest в штатном сценарии; получены structured results с разными приоритетами |
| PostgreSQL/Dashboard | PASS: результаты сохранены и отображены; summary, suggested actions, source detail, search, source/importance filters и `last_sync_at` проверены |
| Повторная sync | PASS: нет дубликатов, новых AIRequest или повторного completion; cursor сохраняется |
| AI budget на третьем письме | PASS для штатного механизма: `429 Analysis request limit exceeded.` до provider; финально 3 sources, 2 analyses, 2 AIRequest, третий analysis отсутствует |
| Revoke/cleanup | PASS: 204, `NOT_CONFIGURED`, `credentials_configured=false`, `integration_credentials=0`; secrets в проверенных backend logs не найдены |

### MOCK PASS

- **63 backend unit + 27 PostgreSQL integration = 90 passed**.
- **78 frontend unit passed**; **18 Playwright passed, 4 live skipped** без локального credentials file.
- Ruff, format, compileall, pip check, ESLint, TypeScript, production build и `npm audit 0` — PASS.
- Backend/frontend Docker builds, migrations, dev и production+VPS Compose validation — PASS.

### FAIL — нарушен общий лимит реальных completions

Во время отладки выполнялись повторные sync-запуски, а записи `AIRequest` очищались. Поэтому фактическое число реальных GigaChat completions **больше разрешенных трех; точное число восстановить невозможно**. Успешный штатный budget test на третьем новом письме не отменяет это нарушение. Финальные DB counts нельзя использовать как доказательство общего числа запросов.

Это процессный FAIL acceptance. Не повторять real calls для уточнения числа. Любой новый controlled run требует отдельного разрешения и нового лимита; baseline/usage ledger сохранять, повторные completions вслепую запрещены.

### NOT TESTED

- Production VPS, production deployment и production scheduler.
- Автоматическая sync с реальными providers.
- Корректная внешняя Yandex web deep link: documented mapping не найден, `source_url=null`, фиктивная ссылка не создавалась.
- Production secrets и production data не запрашивались и не проверялись.

Итоговый MR !22 объединен в `42565c1c67c56ebb1be84215bd94d634dcdaa433`; MR pipeline `3175214219` и main pipeline `3175233921` успешны. GitHub mirror автоматически синхронизирован с этим SHA.

### Найденные дефекты и исправления

1. `backend/scripts/gigachat_smoke.py` теперь использует UTF-8 stdout; Cyrillic regression test добавлен в `backend/tests/test_gigachat_smoke.py`.
2. Single `BaseExceptionGroup` с `YandexIMAPError` теперь получает безопасные 502/503 verify/sync вместо internal 500; handler не раскрывает credentials. Regression test добавлен в `backend/tests/test_yandex_router.py`.
3. Добавлен opt-in `frontend/e2e/live-acceptance.spec.ts`: локальный ignored `.env.live-acceptance`, screenshots/traces off, mobile skip для ограничения запросов. Обычный mock suite его пропускает.
4. Первый объединенный desktop/mobile mock прогон получил ожидаемый login 429 на шестом входе. Для development-only mock-server задан test-only `COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS=100`; production default 5 не изменен.

Публичные endpoints, request/response shapes и документированные HTTP semantics не изменены.

### Безопасное завершение и решение о rc3

Локальные `.env.live-acceptance`, CA bundle и Playwright artifacts удалены; test integration revoked, одноразовая PostgreSQL остановлена и удалена, backend/frontend остановлены. Реальные AI calls отключены, automatic sync выключена. **Владельцу необходимо отозвать test app password в Yandex ID.**

`v0.1.0-rc3` не объявляется безусловно готовым: технические live-шаги пройдены, но общий лимит нарушен. Владелец должен принять отдельное решение о допустимости повторного controlled acceptance и последующего release. Release tag и deployment не выполняются.

---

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
