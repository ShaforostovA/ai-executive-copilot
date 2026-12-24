# Production profiles v1

## Профили на 24.12.2026

| Профиль | Ориентир | Эксплуатация |
|---|---|---|
| LITE | 1 vCPU, 1968 MiB, 511 MiB swap | Кандидат, только закрытая базовая PWA, API, БД и Caddy. Нет теста нагрузки на целевой конфигурации |
| STANDARD | 2 vCPU, 4 GiB | Существующий минимальный серверный профиль. Почта и календарь после настройки |
| FULL | 4 vCPU, 8 GiB плюс диск под модели и аудио | Существующие дополнительные сервисы. Нужны проверенные профили пиков, Qdrant, модели и аккаунты |
| COMPUTE | Узел 2–4 ядра, 4–8 GiB плюс отдельный web-узел | Существующий transcription-compute. Общая защищённая БД и audio storage. Раздельная установка не испытана |

Порог прежнего профиля сохранён. Лимиты и измерения разделены в [протоколе](RESOURCE_BENCHMARK.md). Только новая комбинация compose.prod + compose.closed + compose.lite + compose.lite-host задаёт закрытый LITE. Для остальных профилей по умолчанию действует legacy. Для перехода см. [порядок сохранения данных](VPS_LITE_DEPLOYMENT.md).

## Изменения 18.12.2026

Для рабочего места см. [Windows и Linux LIVE](LOCAL_LIVE.md). В полном профиле для small нужны 1600 MiB и резерв 1024 MiB. Прежнего лимита 2048 MiB было недостаточно. Лимит worker повышен до 3072 MiB. Проверены HTTPS, PostgreSQL, передача файла через meeting_audio и распознавание в Docker Linux/amd64. Внешние провайдеры в этом прогоне недоступны. Профиль 4 GiB остаётся минимальным.

В серверном полном профиле включайте TELEGRAM_INDEX_ENABLED=true только при наличии потребителя очереди и согласия на индексацию. В отдельном compute-worker ту же роль играет COMPUTE_INDEX_ENABLED. Нужны защищённое соединение с общей БД, один и тот же доступный для записи каталог аудио (COMPUTE_AUDIO_DIR), локальные веса, временный диск, совпадающие версии кода и миграций. На web-узле остаются API, UI, Caddy, доступ к PostgreSQL, индексу и потребитель очереди индексации. Перед включением пилота на нескольких узлах требуется общее хранилище счётчиков с атомарным резервированием. Разнесённый запуск не испытывался.

Дата: 16.12.2026. Конфигурация проверяется локально через `docker compose config`; VPS и production credentials не изменялись. Это не live deployment acceptance.

## 1. Выбор профиля

| Профиль | Назначение | Минимальные ресурсы | Ограничения |
|---|---|---|---|
| Minimal VPS | Почта, календарь, Dashboard, auth, PostgreSQL | 2 vCPU, 3.8 GiB RAM | Semantic search, assistant, STT и Telegram по умолчанию выключены |
| Full | Все модули, GigaChat embeddings/minutes, local faster-whisper | **4 vCPU, 8 GiB RAM**, свободный диск для БД/Qdrant/audio/model | Не запускать на текущем VPS; требуется live acceptance |
| Separate compute | Тяжелый STT/minutes вне web node | Compute node: 2–4 vCPU, 4–8 GiB RAM; web node отдельно | Нужны внешний PostgreSQL и один общий audio filesystem |

Память задана через Docker limits и является верхней границей, а не фактическим потреблением. Модель faster-whisper-small локально показала около 545 MiB RSS на коротком synthetic тесте; это не гарантирует отсутствие OOM на длинных/параллельных записях. E5 имеет около 1.20 GiB RSS, но production config использует только GigaChat embeddings и не запускает E5.

## 2. Minimal на существующем VPS

Используются существующие файлы:

```bash
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.vps-4gb.yml
docker compose --env-file /etc/copilot-staging/.env.production config --quiet
docker compose --env-file /etc/copilot-staging/.env.production up -d --pull never --no-build
```

Профиль не включает Qdrant, Telegram или transcription services. `COPILOT_SEMANTIC_ENABLED=false`, `COPILOT_ASSISTANT_ENABLED=false`, `TRANSCRIPTION_PROVIDER=disabled`. Пользовательский интерфейс показывает соответствующие интеграции/возможности только по фактической конфигурации; не следует обещать эти функции в minimal profile.

Memory limits: PostgreSQL 768 MiB, API 768 MiB, migration 384 MiB transient, frontend/Caddy по 192 MiB. Необходимо оставить RAM ОС, Caddy HTTPS и операционным командам. При росте нагрузки сначала измерить `docker stats`, а не добавлять все profiles.

## 3. Full profile на отдельном узле

Требования:

- Ubuntu linux/amd64, минимум 4 vCPU и 8 GiB RAM;
- открытая модель `Systran/faster-whisper-small`, revision `536b0662742c02347bc0e980a01041f333bce120`, предварительно размещенная в `WHISPER_MODEL_DIR`;
- `GIGACHAT_EMBEDDING_DIMENSION` должен быть подтвержден реальным controlled smoke; несовместимые dimension/fingerprint запрещены;
- `GIGACHAT_ENABLED=true` и credentials задаются только после отдельного разрешения владельца;
- Qdrant volume, PostgreSQL и meeting audio volume должны находиться на постоянных дисках.

```bash
export COMPOSE_FILE=infra/compose.prod.yml:infra/compose.telegram.yml:infra/compose.transcription.yml:infra/compose.full.yml
docker compose --env-file /secure/copilot.env --profile telegram --profile transcription config --quiet
docker compose --env-file /secure/copilot.env --profile telegram --profile transcription up -d --pull never --no-build
```

`compose.full.yml` включает Qdrant, semantic worker и assistant в API, GigaChat minutes и local STT worker. `COPILOT_SEMANTIC_RECONCILE_ON_STARTUP=false`: запуск не выполняет незаметный paid backfill. Telegram и transcription profiles включаются только явно.

Для offline RC укажите `APP_VERSION=v1.0.0-rc.1` с начальной буквой v. В Full используйте `TRANSCRIPTION_PROVIDER=faster_whisper`. API и worker должны получать один provider. Worker наследует настройки подключения GigaChat и суточный лимит из тех же переменных, что и API. Для Telegram задайте `TELEGRAM_TRANSPORT=live`, `TELEGRAM_BOT_USERNAME` и `TELEGRAM_BOT_TOKEN` только после разрешения. Compose передаёт токен только сервису доставки. Пока разрешения нет, исключите overlay Telegram и параметр `--profile telegram`. Если использование GigaChat не разрешено, выберите minimal или локальное демо.

Ограничения ресурсов full: Qdrant 768 MiB/1 CPU, STT worker 3072 MiB/2 CPU; остальные limits наследуются из base. Не увеличивать worker concurrency без повторного resource test. Обработка идет по одной записи на worker.

## 4. Отдельный compute worker

`infra/compose.compute-worker.yml` запускает только heavy worker без web services:

```bash
docker compose --env-file /secure/compute.env -f infra/compose.compute-worker.yml config --quiet
docker compose --env-file /secure/compute.env -f infra/compose.compute-worker.yml up -d --pull never --no-build
```

Обязательные защищенные настройки:

- `COMPUTE_DATABASE_URL` — внешний PostgreSQL с asyncpg, доступный только через защищенную сеть;
- `COMPUTE_AUDIO_DIR` — тот же shared audio filesystem, который API монтирует как `/var/lib/copilot/meetings`;
- `WHISPER_MODEL_DIR` — pinned CTranslate2 model, read-only mount;
- GigaChat settings — только после разрешения, общие AI budget limits должны совпадать с web node.

Важно: одинаковое имя Docker volume на двух хостах **не является общим хранилищем**. Использовать проверенный NFS/другой shared filesystem с одинаковыми paths, файловой синхронизацией и permissions UID 10001. Нельзя запускать worker, пока запись/чтение/удаление файлов между API и compute node не проверены. PostgreSQL row/lease fencing остается общим; файлы не должны быть видны частично.

## 5. Health, supervision и очереди

- API `/healthz` — процесс; `/readyz` — PostgreSQL и, при включенном semantic mode, Qdrant collection/model metadata.
- Qdrant имеет container healthcheck и persistent `qdrant_data`.
- Transcription workers обновляют heartbeat file; watchdog завершает зависший subprocess, Docker `restart=unless-stopped` перезапускает упавший parent.
- Docker healthcheck сам по себе не является supervisor для hung job; проверка логов и queue metrics обязательна.
- Notification/Telegram и semantic jobs используют PostgreSQL leases, retry/backoff и fencing. Не обещать exactly-once внешней доставки.

Локальный full-stack orchestration smoke выполнен с явными **mock/test overrides**, не как live production acceptance. API/readiness, Qdrant, frontend/Caddy, Telegram и transcription worker были healthy; PostgreSQL/Qdrant не имели published ports, worker restart восстановился, named volumes сохранились. Idle memory на этом ПК: API ~80 MiB, PostgreSQL ~48 MiB, Qdrant ~21 MiB, Telegram ~64 MiB, STT worker ~56 MiB, frontend ~14 MiB, Caddy ~14 MiB. Эти значения не включают модель и нагрузку. Оценка 4 vCPU/8 GiB остается **предварительной** до полноценного soak test с реальными интеграциями и длинными записями.

Для мониторинга использовать безопасные aggregate queries без содержимого писем/аудио:

```sql
SELECT status, count(*) FROM semantic_index_jobs GROUP BY status;
SELECT status, count(*) FROM transcription_jobs GROUP BY status;
SELECT status, count(*) FROM notification_outbox GROUP BY status;
```

Повторяющиеся FAILED, рост RETRY/LEASED и устаревшие heartbeat требуют диагностики до увеличения attempts или concurrency.

## 6. Backup, audio и Qdrant recovery

- Перед upgrade использовать `infra/scripts/backup_postgres.sh`, проверить SHA-256 и restore на отдельной БД.
- Fernet key хранить в защищенном env и отдельном secret manager; без него сохраненные integration credentials не восстановить.
- PostgreSQL — источник истины для sources, conversations, outbox и meeting metadata.
- Audio backup/retention задается отдельно от БД. Использовать retention/delete_after_processing для минимизации данных; при `keep_for_playback` включить backup и контроль диска. Backup не должен попадать в release artifacts.
- Qdrant backup является operational cache, не источником полномочий. Для controlled recovery выполнить `POST /api/v1/semantic/index` с `mode=incremental` для каждого owner при работающем persistent Qdrant; `mode=rebuild` только после оценки embedding budget.
- Automatic startup reconciliation разрешена только для demo/mock embeddings. Production не выполняет скрытый mass paid backfill.

## 7. Upgrade и rollback

1. Зафиксировать commit SHA, image IDs/digests, текущий Alembic head и backup.
2. Проверить migration на копии БД, включая существующих users/mail/calendar/notifications/meetings/dialogs.
3. Запустить one-shot migrate, затем healthy API/workers и сквозной smoke.
4. При failed healthchecks вернуть предыдущие immutable images без `down -v`.
5. Не выполнять автоматический downgrade БД. Для несовместимых изменений использовать согласованный forward-fix или проверенный restore; rollback image не отменяет миграции.

Все реальные deployment, restore и live API actions требуют отдельного решения владельца.
