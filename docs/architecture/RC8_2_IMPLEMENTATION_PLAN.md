# RC8.2 — план реализации: хранение, очередь, загрузка, API

Дата: 14.12.2026. Автор: Claude Code, ветка `feat/claude/rc8-transcription-core` (план, без кода RC8.2).
Статус: **на согласовании с Kimi в Issue #13**. Миграции RC8.2 не создаются до подтверждения единственного Alembic head.

Основа:
- архитектура `docs/architecture/MEETING_TRANSCRIPTION.md`;
- ядро RC8.1 (`backend/src/copilot_api/transcription/`, Draft MR !44);
- контракт Kimi `docs/architecture/RC6_RC8_INDEXING_CONTRACT.md` (ветка `feat/kimi/rc6-semantic-providers`, MR !45);
- review Kimi `docs/RC8_SEMANTIC_HANDOFF.md`.

Все обязательные уточнения Kimi из §3 и §6 контракта приняты без изменений. В таблице §15 отмечено, где план их реализует.

## 0. Предпосылки и порядок

| Условие | Состояние на 14.12 | Что делаем |
|---|---|---|
| RC4 + RC5 объединены, единственный head | `integration/kimi/rc4-rc5` @ `9678fe2`; head `20261210_0004` (`20261210_0004_rc4_rc5_merge.py`) | RC8.2 ветвится от integration-ветки после подтверждения Kimi в #13 |
| Ревизия RC8 | предложена `rc8_20261214_0001`, `down_revision = "20261210_0004"` | файл создается только после ответа Kimi; при смене head берется фактический |
| Ревизия RC6 | `rc6_20261214_0001` после RC8 (outbox `semantic_index_jobs`) | RC8.2 не создает таблиц RC6 и не пишет в Qdrant |
| CI | pipelines без jobs (#7) | локальные прогоны: SQLite-unit + PostgreSQL 16 + Vitest/Playwright; отчет в MR |
| ffmpeg в CI-образе | не подтвержден | вопрос Kimi в #13; без ffmpeg media-тесты отмечаются skipped, не PASS |

Ветка RC8.2: `feat/claude/rc8-persistence` от `integration/kimi/rc4-rc5` (или от `main` после merge), в нее cherry-pick/rebase ядра RC8.1 по договоренности. Draft MR → integration-ветка, не `main`.

## 1. Объем RC8.2

Входит:
1. модели и одна миграция RC8;
2. репозиторий с owner-предикатами;
3. `PostgresJobSource` (lease, heartbeat, retry, recovery) и точка входа `python -m copilot_api.transcription worker`;
4. хранилище аудио (локальный volume) и потоковая загрузка;
5. согласие, отмена, удаление, retention-обслуживание;
6. API `/api/v1/meetings/*` за флагом;
7. подключение frontend-прототипа к API за флагом capabilities.

Не входит:
- реальные облачные STT (RC8.3), GigaChat-протокол (RC8.4), внешний узел (RC8.5);
- изменение глобального Compose, nginx и production-конфигурации — только предложения в #13;
- таблицы и hooks RC6, вызовы Qdrant/Embeddings;
- notification-событие «Протокол готов» (RC8.4, через RC5 outbox).

## 2. Модели данных

Общие правила, как в существующих моделях:
- UUID PK;
- `organization_id` + `owner_id` (`= principal.user_id`) во всех owner-scoped таблицах, FK `ON DELETE CASCADE` на организацию и пользователя;
- aware `created_at`/`updated_at` (UTC);
- `CHECK` на перечисления (String + CheckConstraint, без PostgreSQL ENUM — проще миграции).

### 2.1. `meeting_recordings`

| Колонка | Тип | Ограничения |
|---|---|---|
| `id` | UUID | PK |
| `organization_id`, `owner_id` | UUID | NOT NULL, FK, индекс `(organization_id, owner_id, created_at DESC)` |
| `title` | varchar(200) | NOT NULL |
| `file_name` | varchar(120) | отображаемое имя после `safe_display_name`; в путях не участвует |
| `storage_key` | UUID | NULL после удаления аудио; UNIQUE; путь строится только из него |
| `audio_format` | varchar(8) | CHECK in (`wav`,`mp3`,`m4a`,`ogg`,`flac`,`webm`) |
| `size_bytes` | bigint | CHECK `> 0` |
| `duration_ms` | integer | NULL до probe; CHECK `>= 0` |
| `language` | varchar(5) | `ru`/`en` |
| `diarize` | bool | |
| `expected_speakers` | smallint | NULL, CHECK 1..20 |
| `meeting_at` | timestamptz | NULL |
| `meeting_timezone` | varchar(64) | NULL; IANA-зона, только если известна (из события RC4 или профиля) |
| `calendar_event_id` | UUID | NULL; проверяется принадлежность владельцу при создании |
| `status` | varchar(16) | `UPLOADING`, `UPLOADED`, `PROCESSING`, `ANALYZING`, `READY`, `FAILED`, `CANCELLED` |
| `stage` | varchar(24) | `ProcessingStage` RC8.1 |
| `progress_percent` | smallint | CHECK 0..100 |
| `error_code` | varchar(32) | NULL; только коды из §5.4 |
| `provider` | varchar(32) | имя провайдера на момент согласия |
| `warnings` | text[] | коды предупреждений RC8.1, без текста |
| `audio_retained_until` | timestamptz | NULL = удаляется сразу после READY |
| `created_at`, `updated_at` | timestamptz | |

`UPLOADING` — метаданные созданы, файл еще не принят (§6). Из него нельзя поставить задачу.

### 2.2. `recording_consents`

| Колонка | Тип | Примечание |
|---|---|---|
| `id` | UUID | PK |
| `recording_id` | UUID | FK CASCADE, UNIQUE (одно согласие на запись) |
| `organization_id`, `owner_id` | UUID | кто подтвердил |
| `consent_text_version` | varchar(32) | версия текста согласия, показанного в UI |
| `provider` | varchar(32) | `mock`/`faster_whisper`/облачный |
| `audio_leaves_infrastructure` | bool | из capabilities на момент согласия |
| `processor` | varchar(200) | NULL для локальной обработки |
| `audio_retention_hours` | integer | показанный срок |
| `confirmed_at` | timestamptz | |

Согласие не попадает в semantic metadata, API-ответы списков и логи.

### 2.3. `transcription_jobs`

| Колонка | Тип | Примечание |
|---|---|---|
| `id` | UUID | PK |
| `recording_id` | UUID | FK CASCADE; частичный UNIQUE на активную задачу: `WHERE status IN ('QUEUED','LEASED','RETRY')` |
| `organization_id`, `owner_id` | UUID | дублируются для owner-scoped выборок и защиты от несовпадения |
| `status` | varchar(16) | `QUEUED`, `LEASED`, `RETRY`, `SUCCEEDED`, `FAILED`, `CANCELLED` |
| `attempts` | smallint | число начатых попыток, CHECK `>= 0` |
| `max_attempts` | smallint | из конфигурации на момент постановки (3) |
| `lease_owner` | varchar(64) | `hostname:pid:uuid4` worker'а |
| `lease_until` | timestamptz | NULL вне `LEASED` |
| `heartbeat_at` | timestamptz | последний heartbeat |
| `next_attempt_at` | timestamptz | NOT NULL; индекс `(status, next_attempt_at)` |
| `cancel_requested` | bool | выставляет API; worker читает в heartbeat |
| `error_code` | varchar(32) | только коды §5.4 |
| `created_at`, `updated_at`, `finished_at` | timestamptz | |

`CHECK (status <> 'LEASED' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL))`.

### 2.4. `transcript_segments`

| Колонка | Тип | Примечание |
|---|---|---|
| `id` | UUID | стабильный ID сегмента (для RC6 `segment_id`) |
| `recording_id` | UUID | FK CASCADE |
| `organization_id`, `owner_id` | UUID | owner-предикат без JOIN |
| `idx` | integer | порядковый номер, `UNIQUE(recording_id, idx)` |
| `start_ms`, `end_ms` | integer | `CHECK (0 <= start_ms AND start_ms <= end_ms)` |
| `speaker_label` | varchar(8) | `S1`…, NULL без диаризации |
| `text` | text | CHECK `length(text) <= 4000` |
| `confidence` | real | NULL или 0..1 |
| `created_at`, `updated_at` | timestamptz | |

Стабильность `id`: при повторной обработке той же записи сегменты перезаписываются целиком. Новые UUID генерируются заново, потому что текст мог измениться. RC6 при этом получает DELETE+UPSERT по `recording_id` — это допускается контрактом (§5 п. 6). Стабильными между regenerate минут должны быть только `item_id` (§2.6).

### 2.5. `meeting_speakers`

`recording_id`, owner-поля, `label` (`S1`…), `display_name` varchar(120) NULL, `speaking_ms`, `UNIQUE(recording_id, label)`. Векторы голоса и биометрические профили не хранятся.

### 2.6. `meeting_minutes`

| Колонка | Тип | Примечание |
|---|---|---|
| `recording_id` | UUID | PK и FK CASCADE (1:1, актуальная версия) |
| `organization_id`, `owner_id` | UUID | |
| `schema_version` | smallint | `1` |
| `summary` | text | ≤ 2000 |
| `decisions` | jsonb | `[{item_id, text, source_segment_ids[]}]` |
| `action_items` | jsonb | `[{item_id, text, assignee, due_date, due_text, source_segment_ids[]}]` |
| `open_questions` | jsonb | `[string]` |
| `warnings` | text[] | коды `GroundingReport` |
| `generated_by` | varchar(64) | `mock-rules`, позже `gigachat:<model>` |
| `generated_at`, `updated_at` | timestamptz | |

JSONB валидируется Pydantic-моделью `StoredMinutes` (extra=forbid) при записи и чтении.

Правила `item_id`:
- новый пункт получает `uuid4`;
- при regenerate пункт сопоставляется со старыми по нормализованному тексту (`evaluation.normalize_text`) и пересечению источников; совпавший пункт сохраняет `item_id`;
- `source_segment_ids` — UUID сегментов. Индексы из экстрактора переводятся в UUID при сохранении.

Правила сроков:
- `due_date` проставляет только `ground_minutes` по формулировке `due_text` и `meeting_at`;
- при `meeting_timezone = NULL` дата не переводится в timezone: хранится календарная дата встречи, как сказано;
- `assignee` — неподтвержденный display text, только если имя прозвучало в источниках.

## 3. Миграция `rc8_20261214_0001`

- `down_revision = "20261210_0004"`, если Kimi подтвердит; иначе фактический single head на момент создания.
- Создает таблицы §2.1–2.6, индексы и CHECK. Существующие таблицы и миграции не меняются.
- `downgrade()` удаляет таблицы в обратном порядке.
- Merge revision в ветке Claude не создается.
- Проверка:
  - `alembic upgrade head` → `downgrade -1` → `upgrade head` на чистом PostgreSQL 16;
  - `alembic heads` = 1;
  - тест сравнения моделей и схемы (autogenerate diff пустой).

## 4. Репозиторий и изоляция владельцев

`MeetingRepository(session)`:
- каждый метод чтения, изменения и удаления принимает `organization_id, owner_id` и ставит оба в `WHERE`;
- `recording_id` из URL никогда не используется без owner-предиката;
- чужая или несуществующая запись → `None` → API `404` (не `403`, чтобы не раскрывать существование);
- `calendar_event_id` при создании проверяется тем же owner-предикатом в таблице событий RC4;
- worker-методы (`JobRepository`) работают по `job_id`, но:
  - `complete`/`fail` сверяют `job.organization_id/owner_id` с записью;
  - при расхождении результат отбрасывается, код `owner_mismatch` в лог.

Тесты изоляции — матрица по всем endpoints. Две организации × два пользователя: чужая запись → 404 на GET, PATCH, DELETE, cancel, transcript, minutes, regenerate. Отдельный тест — что SQL каждого метода содержит оба предиката.

## 5. Очередь: `PostgresJobSource`

Реализует протокол `JobSource` RC8.1 без изменения worker-логики.

### 5.1. Claim

```sql
UPDATE transcription_jobs SET
  status = 'LEASED', attempts = attempts + 1,
  lease_owner = :worker, lease_until = now() + :lease, heartbeat_at = now(), updated_at = now()
WHERE id = (
  SELECT id FROM transcription_jobs
  WHERE (status IN ('QUEUED','RETRY') AND next_attempt_at <= now())
     OR (status = 'LEASED' AND lease_until < now())      -- восстановление после падения
  ORDER BY next_attempt_at, created_at
  FOR UPDATE SKIP LOCKED
  LIMIT 1)
RETURNING …;
```

- В той же транзакции запись переводится в `PROCESSING`.
- `JobSpec` собирается из записи. `audio_path` резолвится из `storage_key` и проверяется на нахождение внутри корня хранилища.
- `attempts` растет при каждом claim, включая восстановление после истекшего lease. Так падающий на конкретном файле worker (OOM) не зацикливается: при `attempts > max_attempts` задача сразу `FAILED/worker_crashed`.

### 5.2. Lease и heartbeat

- lease 5 мин, heartbeat каждые 60 с в watcher RC8.1 (`_watch`). Отдельная короткая транзакция:
  `UPDATE … SET lease_until = now()+lease, heartbeat_at = now() WHERE id=:id AND lease_owner=:me AND status='LEASED' RETURNING cancel_requested`.
- 0 строк — lease потерян (истек, задачу забрал другой worker, запись удалена). Worker отменяет свою работу с причиной `lease_lost`, результат не пишет.
- `cancel_requested` читается тем же запросом. Это реализация `cancel_requested()` протокола.

### 5.3. Завершение (идемпотентно)

`complete(job_id, result)` — одна транзакция:
1. `SELECT … FOR UPDATE` задачи с `lease_owner = me AND status = 'LEASED'`; иначе no-op (результат устарел);
2. `DELETE FROM transcript_segments WHERE recording_id = …`, затем вставка сегментов батчами по 500;
3. `meeting_speakers` (upsert по label, `display_name` сохраняется);
4. `meeting_minutes` upsert с сохранением `item_id` (§2.6);
5. запись: `READY`, `stage DONE`, `progress 100`, `warnings`, `duration_ms`; задача: `SUCCEEDED`, `finished_at`;
6. если `audio_retained_until IS NULL` — `storage_key` переносится в `pending_audio_deletions`. Это служебная таблица в той же миграции, только `storage_key` и `delete_after`; файл удаляется после commit.

`READY` появляется только в этой транзакции. Частичный результат не виден и не индексируется. Повтор `complete` после сбоя связи безопасен: шаг 1 делает его no-op.

### 5.4. Ошибки, retry, backoff

| Исход worker (RC8.1) | Задача | Запись | Повтор |
|---|---|---|---|
| `READY` | `SUCCEEDED` | `READY` | — |
| `RETRY` (`engine_unavailable`, `insufficient_storage`, `worker_shutdown`, `result_store_failed`) | `RETRY`, `next_attempt_at = now + backoff` | `UPLOADED`, `stage QUEUED` | да, пока `attempts < max_attempts` |
| `FAILED` (`unsupported_format`, `too_long`, `no_audio`, `media_timeout`, `timeout`, `unknown`, исчерпаны попытки) | `FAILED` | `FAILED`, `error_code` | нет |
| `CANCELLED` | `CANCELLED` | `CANCELLED` | нет |

- Backoff: `min(30 мин, 30 с × 2^(attempts−1)) × U(0.8, 1.2)`.
- `worker_shutdown` не тратит попытку: при SIGTERM `attempts` уменьшается на 1 и задача уходит в `RETRY` с `next_attempt_at = now()`.
- Код ошибки — только из закрытого списка (CHECK в БД). Текст исключений, пути и фрагменты записи не сохраняются.

### 5.5. Падение worker и перезапуск

- SIGKILL/OOM: lease истекает через ≤ 5 мин, задача забирается заново (§5.1), `attempts` растет.
- Временные каталоги убитого worker'а удаляет `sweep_stale_work_dirs` при старте (RC8.1 review, F4).
- SIGTERM: `run_forever` отменяет текущую задачу (`shutdown`), ffmpeg убивается вместе с группой процессов. Задача возвращается `RETRY` без штрафа.
- Зависший поток faster-whisper (между сегментами нет проверок) не прерывается изнутри. Защита — `job_timeout_minutes` и внешний перезапуск контейнера по heartbeat-файлу (healthcheck: mtime `/tmp/worker-heartbeat` не старше 3 мин).

### 5.6. Точка входа worker

`python -m copilot_api.transcription worker`:
- `TranscriptionSettings` + общий `DATABASE_URL`;
- `ensure_allowed_for_environment`;
- проверка ffmpeg/ffprobe — при отсутствии выход с кодом 78;
- `sweep_stale_work_dirs`;
- обработчики SIGTERM/SIGINT;
- один `TranscriptionWorker` (concurrency 1). `worker_concurrency > 1` — несколько процессов, не потоков;
- обслуживание retention (§9) раз в 10 мин в idle-цикле.

Compose-сервис `transcription-worker` в RC8.2 не добавляется в глобальный файл. Предложение для Kimi в #13: тот же образ, отдельная команда, `cpus: 1`, `mem_limit: 768m` (mock/cloud), volume `transcription-audio` (rw только у API и worker), `read_only: true` + tmpfs для work_dir, `user: 10001`, без публикации портов.

## 6. Потоковая загрузка

Проблема: multipart через `UploadFile` сначала целиком разбирается Starlette в spooled temp-файл, до проверки лимита. Решение — двухшаговая загрузка без multipart:

1. `POST /api/v1/meetings/recordings` (JSON `RecordingCreate`):
   - поля: `title`, `file_name`, `size_bytes`, `meeting_at`, `language`, `diarize`, `expected_speakers`, `calendar_event_id`, `consent_confirmed`, `consent_text_version`;
   - проверки: согласие, лимит размера по заявленному `size_bytes`, квоты (§6.1), капабилити;
   - создает запись `UPLOADING` и согласие;
   - → `201 RecordingView` + `upload_url` (`/api/v1/meetings/recordings/{id}/content`).
2. `PUT /api/v1/meetings/recordings/{id}/content` (`application/octet-stream`):
   - обязателен `Content-Length`, равный заявленному `size_bytes` (иначе `411/422`); `Transfer-Encoding: chunked` без длины → `411`;
   - тело читается `request.stream()` блоками по 1 МБ: счетчик байт, прерывание при превышении лимита → `413` и удаление `.part`;
   - первые 64 байта — `audio.validate_upload` (сигнатура, расширение, `format_mismatch`) до записи остального;
   - запись в `<root>/tmp/<uuid>.part` (`O_CREAT|O_EXCL`, `0600`), `fsync`, `rename` в `<root>/audio/<org>/<storage_key>`;
   - перед приемом проверяется свободное место: `free − size_bytes ≥ 15 %` тома, иначе `503 storage_full`;
   - одна транзакция: запись `UPLOADED/QUEUED`, задача `QUEUED`. Повторный PUT по `UPLOADED` → `409`;
   - обрыв соединения: `.part` удаляется, запись остается `UPLOADING`. Через 24 ч ее удаляет обслуживание (§9).

### 6.1. Лимиты и квоты

| Лимит | Значение по умолчанию | Ответ |
|---|---|---|
| размер файла | `max_upload_mb` 200 | 413 `file_too_large` |
| длительность | `max_duration_minutes` 180 (проверяет worker после нормализации) | `FAILED too_long` |
| активные задачи владельца | 2 (`UPLOADING`+`UPLOADED`+`PROCESSING`) | 409 `active_job_exists` |
| хранимое аудио владельца | 2 ГБ | 507 `quota_exceeded` |
| частота создания | 10/ч на пользователя, существующий rate limiter | 429 |

Лимит тела на reverse proxy (`client_max_body_size`) — глобальная конфигурация, только предложение Kimi. В приложении лимит проверяется независимо.

Отдача аудио пользователю в RC8.2 не делается (нет endpoint скачивания).

## 7. Согласие

- `consent_confirmed` должен быть `true`, иначе `422 consent_required`.
- `consent_text_version` — известная серверу версия, иначе `422 consent_version_unknown`. Тексты версий лежат в коде frontend и backend: `meetings/consent.ts` и `transcription/consent.py`.
- В `recording_consents` сохраняются версия, провайдер, `audio_leaves_infrastructure`, `processor` и срок хранения из текущих capabilities.
- Worker перед обработкой сравнивает настроенного провайдера с провайдером согласия. Если сейчас аудио уйдет туда, на что владелец не соглашался (например, согласие на локальную обработку, а включен облачный STT), задача `FAILED consent_mismatch`, аудио не отправляется.
- Отзыв согласия = удаление записи (§8).

## 8. Отмена и удаление

`POST /recordings/{id}/cancel`:
- в `UPLOADING`/`UPLOADED`/`QUEUED` — сразу `CANCELLED`, задача `CANCELLED`, аудио в `pending_audio_deletions`;
- в `PROCESSING` — `cancel_requested = true`. Worker видит флаг в heartbeat за ≤ 60 с: ffmpeg убивается, временные файлы удаляются, `CANCELLED`. Ответ `202` с текущим состоянием;
- в финальных статусах → `409`.

`DELETE /recordings/{id}` (жесткое удаление):
1. одна транзакция:
   - `cancel_requested` активной задачи;
   - `storage_key` → `pending_audio_deletions`;
   - `DELETE meeting_recordings` (CASCADE: согласие, задача, сегменты, спикеры, протокол);
   - отмена строк RC5 `notification_outbox` с этой записью как источником (в RC8.2 таких нет, hook заложен);
2. после commit — удаление файла. При ошибке файл остается в `pending_audio_deletions` до следующего обслуживания;
3. worker, обрабатывавший запись, получает 0 строк в heartbeat (`lease_lost`) и ничего не пишет.

Qdrant не вызывается: RC6 позже добавит DELETE-job в той же транзакции (контракт §5).

`DELETE /recordings/{id}/audio` — только файл; запись и расшифровка остаются, `storage_key = NULL`. Во время обработки → `409`.

## 9. Retention

| Объект | Срок | Механизм |
|---|---|---|
| аудио после `READY` | `audio_retention_hours` (по умолчанию 0 — сразу) | `complete()` ставит `delete_after`; обслуживание удаляет |
| аудио `FAILED`/`CANCELLED` | сразу после финального статуса | то же |
| `UPLOADING` без файла | 24 ч | обслуживание удаляет запись |
| `.part` и осиротевшие файлы (нет строки с таким `storage_key`) | 24 ч по mtime | сверка каталога с БД |
| временные каталоги worker | после задачи; при старте — старше 2× таймаута | RC8.1 |
| расшифровка и протокол | до удаления владельцем | опционально `transcript_retention_days` организации — RC8.5 |

Обслуживание — идемпотентная функция `run_retention(now)` в worker. Ее можно вызвать и из CLI (`python -m copilot_api.transcription retention`). В логах только количества.

## 10. API endpoints

Префикс `/api/v1/meetings`. Сессия, Origin/CSRF и формат ошибок — существующие механизмы. Router подключается только при `COPILOT_TRANSCRIPTION_PROVIDER != disabled`; иначе endpoints, кроме capabilities, → `503 transcription_disabled`.

| Метод и путь | Ответ | Примечание |
|---|---|---|
| `GET /capabilities` | 200 `CapabilitiesView` | |
| `POST /recordings` | 201 `RecordingView` + `upload_url` | §6 шаг 1 |
| `PUT /recordings/{id}/content` | 202 `RecordingView` | §6 шаг 2 |
| `GET /recordings?limit&cursor` | 200 список | keyset по `(created_at, id)` |
| `GET /recordings/{id}` | 200 `RecordingView` | polling 5–10 с |
| `POST /recordings/{id}/cancel` | 200/202 | §8 |
| `GET /recordings/{id}/transcript?cursor&limit` | 200 `TranscriptView` / 409 | `limit ≤ 500` |
| `PATCH /recordings/{id}/speakers` | 200 | только метки этой записи |
| `GET /recordings/{id}/minutes` | 200 `MinutesView` / 409 | `item_id`, `source_segment_ids` |
| `POST /recordings/{id}/minutes:regenerate` | 202 | RC8.4 (GigaChat); в RC8.2 → 501 |
| `DELETE /recordings/{id}` | 204 | §8 |
| `DELETE /recordings/{id}/audio` | 200 | §8 |

Изменения к `docs/MEETING_TRANSCRIPTION_API_CONTRACT.md`:
- двухшаговая загрузка вместо multipart;
- поля `item_id` и `source_segment_ids`;
- коды `consent_version_unknown`, `quota_exceeded`, `consent_mismatch`.

Контракт обновляется в RC8.2 вместе с кодом; общий `docs/API_CONTRACT.md` — только после согласования.

## 11. Frontend

- `frontend/src/meetings/api.ts` — клиент строго по контракту (типы из `types.ts`). Тот же `MeetingsDataSource`-интерфейс, что у `mockData.ts`, переключение по capabilities (`enabled`).
- Загрузка:
  - `XMLHttpRequest` для прогресса отправки (у `fetch` его нет);
  - `credentials: include`, заголовок Origin ставит браузер;
  - отмена через `abort()` + `POST cancel`.
- Polling статуса 5 с → 10 с → 30 с с остановкой на финальных статусах и при скрытой вкладке.
- Маршрут `/meetings` и пункт навигации требуют правки общего роутера и меню — отдельный маленький коммит после согласования с Kimi; до этого страница доступна только в dev-сборке.
- Тексты согласия версионируются (`consent_text_version`) и показывают `processor` и `audio_retention_hours` из capabilities.
- Playwright:
  - mock-провайдер, синтетический WAV из фикстуры;
  - загрузка → статус → протокол → удаление;
  - отказ без согласия; 413;
  - чужая запись → 404 (второй пользователь).

## 12. Тесты RC8.2

| Уровень | Что проверяется |
|---|---|
| unit (SQLite/без БД) | backoff/jitter, маппинг исходов §5.4, `StoredMinutes`, сопоставление `item_id`, проверки upload (лимиты, `Content-Length`, сигнатура) |
| PostgreSQL 16 | миграция up/down/up; claim двумя сессиями одновременно (одна задача ровно одному worker); истекший lease → повторный claim и `attempts`; heartbeat после потери lease; идемпотентный `complete` (двойной вызов); `READY` только с сегментами (сбой посреди транзакции → нет частичных данных); cancel во время обработки; DELETE во время обработки (worker не пишет); каскад; квоты; изоляция владельцев |
| API | все endpoints × владелец/чужой/аноним; CSRF на POST/PUT/DELETE; потоковый PUT с обрывом и превышением; 503 при выключенном флаге |
| worker e2e | mock-провайдер + реальный ffmpeg: upload → READY → аудио удалено; SIGTERM → `RETRY` без штрафа |
| frontend | Vitest для `api.ts` и polling; Playwright сценарии §11 |

Синтетические данные: `rc8_audio_fixtures.write_wav` и espeak-ng-скрипт бенчмарка. Реальные записи не используются.

## 13. Разбиение на коммиты

1. `feat(rc8.2): models + migration rc8_20261214_0001` — после подтверждения head.
2. `feat(rc8.2): meeting repository with owner predicates`.
3. `feat(rc8.2): PostgresJobSource (lease, heartbeat, retry, recovery)`.
4. `feat(rc8.2): audio storage + streaming upload + retention`.
5. `feat(rc8.2): meetings API router (flagged)`.
6. `feat(rc8.2): worker entrypoint`.
7. `feat(rc8.2): frontend API client` (+ маршрут после согласования).
8. `docs(rc8.2)`: контракт, handoff, отчет тестов.

## 14. Вопросы к Kimi (Issue #13)

1. Подтвердить `20261210_0004` как head для `rc8_20261214_0001`, или назвать head после merge integration-ветки в `main`.
2. От какой ветки создавать `feat/claude/rc8-persistence`: `integration/kimi/rc4-rc5` или `main` после merge?
3. Двухшаговая загрузка (`POST` метаданных + `PUT` тела) вместо multipart — согласны? Нужен ли `client_max_body_size` 210m только для `/api/v1/meetings/recordings/*/content`?
4. Compose-сервис `transcription-worker` (§5.6) — добавит Kimi в глобальный файл или Claude отдельным override-файлом?
5. CI-образ: добавить pinned ffmpeg (Debian bookworm `ffmpeg 5.1.x`) в backend test job?
6. Маршрут `/meetings` в общем роутере и меню — можно отдельным коммитом в RC8.2?
7. Пересоздание UUID сегментов при повторной обработке (§2.4) — устраивает RC6 (DELETE+UPSERT по `recording_id`)?

## 15. Соответствие требованиям Kimi

| Требование (контракт RC6/RC8) | Где в плане |
|---|---|
| owner-предикаты `organization_id + owner_id` | §4 |
| статусы задач, attempts, lease, `next_attempt_at`, bounded error codes | §2.3, §5 |
| сегменты: UUID, `UNIQUE(recording_id, idx)`, check `start_ms/end_ms` | §2.4 |
| minutes 1:1, `schema_version`, `item_id`, `due_text`, source IDs | §2.6 |
| `due_date` только из явного срока, без выдуманной timezone | §2.6, RC8.1 review F7–F8 |
| consent вне semantic metadata | §2.2 |
| `READY` в той же транзакции, что сегменты/протокол | §5.3 |
| hard delete: строки, аудио, notification jobs; без Qdrant | §8 |
| worker: SKIP LOCKED, heartbeat, backoff+jitter, max attempts, SIGTERM, идемпотентность | §5 |
| внешний узел: узкий API, HTTPS, короткие одноразовые URL | RC8.5, без изменений |
| ffmpeg в CI или явные skipped | §0, §14 п. 5 |
