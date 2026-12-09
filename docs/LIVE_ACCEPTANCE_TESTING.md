# Live Acceptance Testing — GigaChat и Yandex Mail

Статус: **функциональные live-шаги выполнены локально 09.12.2026; исторический процессный FAIL сохранен**. Независимый persistent completion limit добавлен после испытаний и проверен только mock HTTP/PostgreSQL tests. Новые реальные запросы не выполнялись и требуют отдельного разрешения владельца.

## 1. Фактический результат 09.12.2026

База испытаний: `a970aa0eb69a51582256cb36d5b73e0e039cbf40`. Regression fixes объединены MR !22–!23. Использовались изолированная локальная PostgreSQL, technical user/mailbox, только synthetic письма и выключенный scheduler. Production VPS не изменялся.

### LIVE PASS

| Проверка | Фактический результат |
|---|---|
| GigaChat OAuth/TLS | PASS: token получен по HTTPS. На Windows использованы экспортированные публичные корневые CA через `SSL_CERT_FILE`; certificate/hostname validation не отключались |
| Structured output | PASS: валидный Pydantic `AttentionItem` с priority, summary, importance reason и suggested action |
| Read-only IMAP | PASS: TLS/read-only smoke, без публикации содержимого и credentials |
| Independent verify | PASS после одного transient timeout: `CONNECTED`, `credentials_configured=true`; перед sync `AIRequest=0` |
| Два synthetic письма | PASS: 2 sources, 2 analyses, 2 AIRequest в штатном сценарии; разные приоритеты |
| PostgreSQL/Dashboard | PASS: summary, suggested actions, source detail, search, filters и `last_sync_at` |
| Повторная sync | PASS: нет дубликатов, новых AIRequest или повторного completion |
| AI budget на третьем письме | PASS для штатного механизма: `429 Analysis request limit exceeded.` до provider |
| Revoke/cleanup | PASS: 204, `NOT_CONFIGURED`, credentials удалены; secrets в проверенных logs не найдены |

### Исторический процессный FAIL

Во время отладки выполнялись повторные sync-запуски, а записи `AIRequest` очищались. Фактическое число реальных GigaChat completions **больше разрешенных трех; точное число восстановить невозможно**. Штатный budget test не отменяет нарушение. Финальные DB counts не являются доказательством общего числа запросов.

Этот FAIL остается частью истории acceptance и не заменяется PASS после добавления ограничителя.

### NOT TESTED после добавления ограничителя

- Реальные GigaChat/IMAP повторно не вызывались; новый ограничитель проверен только mock HTTP transport и PostgreSQL tests.
- Production VPS/deployment, production scheduler и automatic sync с реальными providers.
- Yandex web deep link: documented mapping не найден, `source_url=null`.

## 2. Независимый persistent completion limit

### 2.1. Назначение и границы

Ограничитель предназначен только для controlled local live acceptance. Он дополняет, а не заменяет production per-owner `AIRequest` budget.

| Настройка | Безопасное значение по умолчанию | Назначение |
|---|---|---|
| `COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT` | Пусто/`None` — limiter выключен; standalone smoke требует явное значение | Общий лимит для smoke и приложения, например `3` |
| `COPILOT_LIVE_ACCEPTANCE_COMPLETION_COUNTER_PATH` | `~/.copilot-live-acceptance/completion-counter.json`; `.env.example` задает `.live-acceptance/completion-counter.json` | Общий persistent JSON-счетчик всех live processes |

`environment=production` с заданным completion limit отклоняется настройками. Production Compose не передает эти переменные, поэтому обычные пользователи не получают глобальный лимит на три запроса.

### 2.2. Гарантии реализации

- Списание выполняется непосредственно перед каждым HTTP completion POST. OAuth не считается completion.
- Повтор после HTTP 401 — новое списание. HTTP 4xx/5xx, timeout и network failure также расходуют попытку.
- Standalone smoke и backend используют один `GigaChatProvider` и один configured counter path.
- JSON содержит только `version` и `count`; tokens, passwords, email content и AI responses не сохраняются.
- Counter не зависит от PostgreSQL и не сбрасывается при `TRUNCATE`, restart backend или повторном запуске smoke.
- OS-level exclusive file lock сериализует processes; atomic replace не дает читать частично записанный JSON.
- Ожидание lock выполняется через `asyncio.to_thread`, не блокируя event loop backend.
- Повреждение, неподдерживаемая версия, отрицательный/неверный count или недоступность файла блокируют completion: fail closed.
- Исчерпание лимита вызывает `LiveCompletionLimitError`, совместимую с существующим 429 handling. Ошибка счетчика вызывает безопасную `LiveCompletionCounterError` без внутренних details.

Нельзя удалять, редактировать или заменять counter для получения дополнительных completions. Для нового разрешенного владельцем испытания выбирается **новый run ID и новый путь**, а не сброс старого результата.

### 2.3. Mock regression evidence

- **75 backend unit + 28 PostgreSQL integration = 103 passed**.
- Шесть parallel processes при limit 3: ровно 3 consumed и 3 blocked.
- Provider restart после HTTP 503: второй completion POST не отправляется.
- Limit 1 и ответ 401: первый completion отправлен, automatic retry остановлен до HTTP.
- Corrupt counter: completion POST не отправляется.
- PostgreSQL test: после `TRUNCATE ai_requests` новый limiter instance по-прежнему блокирует запрос.
- Production settings с live acceptance limit отклоняются.

Все HTTP checks используют `httpx.MockTransport`; реальных GigaChat requests не было.

## 3. Актуальный controlled local protocol

Не использовать production VPS, production PostgreSQL или `environment=production`. Старые staging-команды из предыдущих revisions заменены этим протоколом, чтобы live limiter нельзя было случайно обойти.

### 3.1. Разрешения и synthetic данные

Перед запуском владелец отдельно разрешает:

- один standalone synthetic GigaChat completion;
- максимум два completions при синхронизации двух писем;
- read-only OAuth/IMAP verification и получение двух, затем третьего synthetic письма.

Нужны technical GigaChat account, отдельный technical Yandex mailbox и три искусственных письма без личных/коммерческих данных. Scheduler должен оставаться выключенным.

### 3.2. Защищенный локальный ввод

Создать `.env.live-acceptance` локально в защищенном редакторе. Не передавать значения через чат и не вставлять их в командную строку:

```bash
cd <LOCAL_REPOSITORY>
umask 077
touch .env.live-acceptance
chmod 600 .env.live-acceptance
git check-ignore -v .env.live-acceptance
```

Шаблон без реальных значений:

```dotenv
COPILOT_ENVIRONMENT=development
COPILOT_DATABASE_URL=postgresql+asyncpg://copilot_test:<local-test-password>@127.0.0.1:55432/copilot_test
COPILOT_SESSION_COOKIE_SECURE=false
COPILOT_CREDENTIAL_ENCRYPTION_KEY=<local-test-fernet-key>
COPILOT_GIGACHAT_ENABLED=true
COPILOT_GIGACHAT_CREDENTIALS=<owner-supplied-technical-key>
COPILOT_GIGACHAT_SCOPE=GIGACHAT_API_PERS
COPILOT_GIGACHAT_MODEL=GigaChat-2
COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT=2
COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT=3
COPILOT_LIVE_ACCEPTANCE_COMPLETION_COUNTER_PATH=<absolute-path>/.live-acceptance/<new-run-id>/completion-counter.json
COPILOT_YANDEX_AUTO_SYNC_ENABLED=false
YANDEX_EMAIL=<technical-mailbox>
YANDEX_APP_PASSWORD=<technical-app-password>
```

Все процессы одного run должны получать **одинаковый absolute counter path**. Если файл уже существует, не удалять его: проверить count и остановиться. Для нового разрешенного run выбрать новый `<new-run-id>`.

Загрузить значения в текущую Git Bash-сессию без вывода:

```bash
set -a
source .env.live-acceptance
set +a
```

Создать отдельную одноразовую PostgreSQL 17 и применить migrations по `docs/TEAM_WORKFLOW.md`. Не направлять `COPILOT_DATABASE_URL` в production.

### 3.3. Standalone OAuth/TLS/structured output

```bash
backend/.venv/Scripts/python.exe backend/scripts/gigachat_smoke.py --confirm-live
```

На Linux использовать `backend/.venv/bin/python`. Smoke без `COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT` завершается до provider initialization.

Ожидается один completion и валидированный Pydantic `AttentionItem`; counter становится `count=1`. TLS validation не отключать. При certificate error использовать только проверенный доверенный system CA source; не переносить непроверенный Windows bundle в Linux/production.

### 3.4. Read-only IMAP и independent verify

```bash
backend/.venv/Scripts/python.exe backend/scripts/yandex_imap_smoke.py --confirm-read-only --limit 1
```

Запустить backend с той же loaded env и frontend по `docs/TEAM_WORKFLOW.md`, войти technical user и подключить mailbox. «Проверить подключение» должно вернуть `CONNECTED` без UID SEARCH/FETCH содержимого, GigaChat и AIRequest.

Counter остается `count=1`. IMAP verification не расходует completion limit.

### 3.5. Два письма, repeat и третье письмо

1. Оставить в INBOX два synthetic письма и нажать «Синхронизировать сейчас».
2. Проверить 2 sources/2 analyses, Dashboard, разные приоритеты, summary/actions/source/search/filters и `last_sync_at`.
3. Persistent counter должен быть `count=3`: один standalone + два sync completions. `AIRequest=2`, поскольку standalone не пишет application ledger.
4. Повторить sync без новых писем: нет дубликатов, AIRequest и counter не изменяются.
5. Добавить третье synthetic письмо. При application daily limit 2 ожидается `429 Analysis request limit exceeded.` до provider; counter остается `count=3`.

Не очищать `AIRequest` и не повторять sync для проверки внешнего лимита на реальном API. Его fail-closed/retry behavior проверен mock tests. Очистка БД в отдельном regression test не сбрасывает counter.

### 3.6. Revoke и завершение

Нажать «Отключить» и подтвердить. Ожидается `NOT_CONFIGURED`, `credentials_configured=false`, удаление ciphertext. Проверить приватно logs на отсутствие secrets, затем:

- остановить backend/frontend и одноразовую PostgreSQL;
- установить `COPILOT_GIGACHAT_ENABLED=false` для любого дальнейшего локального запуска;
- удалить `.env.live-acceptance` и временный CA bundle, если он создавался;
- сохранить counter только как локальный audit record, не добавлять в Git;
- отозвать test app password в Yandex ID;
- оставить automatic sync выключенной.

## 4. Диагностика безопасных ошибок

| Код/симптом | Причина | Безопасное действие |
|---|---|---|
| 401 | Session/login или provider token | Проверить technical credentials; не повторять completion вслепую |
| 403 `csrf_rejected` | Неразрешенный Origin | Проверить local `COPILOT_ALLOWED_ORIGINS` |
| 429 analysis | Production per-owner budget или `LiveCompletionLimitError` | Остановить completions; не очищать ledger/counter |
| `LiveCompletionCounterError` | Counter недоступен/поврежден | Не запускать completion; проверить path, permissions и JSON вручную без сброса |
| 502 IMAP | Неверные app credentials/IMAP permission | Replace credentials только после диагностики |
| 503 mailbox/verification | Network, revoked или credential-storage error | Проверить connection и временную доступность IMAP |
| 503 provider | OAuth/completion/schema/counter failure | Проверить тип ошибки и counter; не использовать DEMO fallback |
| TLS certificate error | Нет доверенной цепочки | Проверить системные CA; никогда не отключать validation |

## 5. Критерии готовности к релизу

- Исторические LIVE PASS и процессный FAIL явно разделены; новый limiter не объявляется live-tested.
- Mock regression подтверждает общий persistent limit, retries, failures, parallel processes и DB clear.
- Production default не включает live limiter или automatic sync.
- CI, migrations, Docker/Compose, secret scan и offline artifacts проверены.
- Новый controlled live run выполняется только после отдельного разрешения владельца с новым counter path.
- Release tag и offline deployment требуют отдельного решения владельца.
