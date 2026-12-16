# RC6/RC8 — контракт семантического индексирования встреч

Дата: 15.12.2026. Статус: контракт реализован в `integration/kimi/rc6-rc8` на RC8 persistence !48. Общие search/RAG API включены как optional local candidate; production Qdrant/external APIs не вызывались.

## 1. Источник истины и границы

PostgreSQL остается источником истины для писем, календаря, записей, транскриптов, протоколов, решений и поручений. Qdrant — только удаляемый и полностью восстанавливаемый индекс. RC8 не вызывает Qdrant/GigaChat Embeddings и не реализует RC6.

При расхождении ответ и citations строятся только по свежим PostgreSQL-записям, повторно прочитанным с `organization_id` и `owner_id` из server principal. Наличие vector в Qdrant не доказывает существование или доступность источника.

## 2. Порядок migrations

Текущий проверенный RC4+RC5 head — `20261210_0004`. Новых revisions ветка semantic providers не добавляет.

```text
20261210_0004 (RC4+RC5 integration)
└── rc8_20261214_0001 (RC8 persistence; предлагаемый уникальный ID)
    └── rc6_20261214_0001 (semantic indexing outbox + persistent conversation history)
```

- RC8.2 опубликован как `rc8_20261214_0001` и является единственным parent RC6 revision.
- RC8.2 не зависит от таблиц Qdrant/indexing outbox и не пишет в них напрямую.
- RC6 persistence создает outbox/history после RC8 schema и подключает producer hooks без изменения опубликованных RC8 migrations. Backfill существующих sources выполняется явной reconciliation командой.
- Параллельные heads отсутствуют. Следующая migration использует тогдашний единственный head через Issue #13.

## 3. PostgreSQL-модели RC8

Сохраняется проект Claude `MEETING_TRANSCRIPTION.md` со следующими обязательными уточнениями:

- Все owner-scoped записи доступны только по `organization_id + owner_id`; FK на `meeting_recordings` не заменяет owner predicate в repository/API.
- `meeting_recordings`: UUID `id`, owner fields, title, storage_key, format/size/duration, optional `meeting_at` и `calendar_event_id`, status/stage/progress/error/provider, retention и aware `created_at/updated_at`.
- `transcription_jobs`: UUID `id` и `recording_id`, owner fields, QUEUED/LEASED/RETRY/SUCCEEDED/FAILED/CANCELLED, attempts, lease owner/until, next_attempt_at, bounded error code и timestamps. Сырые provider errors, пути и текст встречи не сохраняются в error.
- `transcript_segments`: стабильный UUID `id`, `recording_id`, `idx`, integer `start_ms/end_ms`, optional anonymous `speaker_label`, text, optional confidence и timestamps. `UNIQUE(recording_id, idx)`, checks `0 <= start_ms <= end_ms`.
- `meeting_speakers`: только метки внутри записи и ручные display names; voice embeddings/биометрические профили запрещены.
- `meeting_minutes`: recording 1:1 для актуальной версии, summary/open_questions, `schema_version`, generator и timestamps.
- `minutes_items`: отдельные decisions/action items со стабильным UUID `item_id`, kind/origin/review/edited flags, text, optional assignee/due fields и timestamps. Обычное редактирование сохраняет `item_id`; полная регенерация транскрипта использует DELETE+UPSERT по recording ID. `due_date` заполняется только из явно подтвержденного срока; исходный `due_text` и source segment IDs сохраняются. Неоднозначный срок не преобразуется в выдуманную дату/timezone.
- `recording_consents`: факт согласия, версия текста, provider и время. Consent не включается в semantic metadata.

Повторная обработка перезаписывает шаг в одной PostgreSQL transaction. Статус `READY` публикуется только после сохранения segments/minutes; частично сохраненный transcript не индексируется как готовый.

## 4. Единый `SemanticDocument`, schema_version=1

Реализация: `backend/src/copilot_api/infrastructure/semantic/interfaces.py`.

| Поле | Тип | Правило |
|---|---|---|
| `organization_id` | UUID | Только из authenticated principal/server-side source |
| `owner_id` | UUID | Обязательный второй isolation key |
| `source_id` | string | Mail/calendar source UUID; для всех артефактов встречи — `recording_id` |
| `source_type` | string | `yandex_email`, `yandex_calendar`, `transcript_segment`, `meeting_minutes`, `meeting_decision`, `meeting_action_item` |
| `content` | string | Текст для embedding; не сохраняется в Qdrant payload |
| `content_hash` | lowercase SHA-256 | Hash canonical indexing input, включая search-relevant metadata; unchanged input не вызывает embeddings |
| `created_at` | aware datetime | Время создания источника, хранить/сравнивать в UTC |
| `updated_at` | aware datetime | Версия источника; не время запуска indexer |
| `metadata` | JSON object | Только allowlisted citation/filter fields |
| `segment_id` | string/null | UUID transcript segment или decision/action `item_id`; null для whole minutes/mail/calendar |
| `start_time`, `end_time` | float seconds/null | Оба заданы только для timed segment; RC8 конвертирует `start_ms/1000` |
| `schema_version` | integer | Сейчас `1`; несовместимая интерпретация требует новой версии и rebuild |

`index_key` — percent-encoded `source_type:source_id:segment_id`. Point ID — `UUIDv5(namespace, organization_id:owner_id:index_key)`. Это исключает delimiter collisions и duplicates при повторном upsert.

Для decisions/action items `source_id=recording_id`, а `segment_id=item_id`; поэтому одна owner-scoped deletion по recording ID удаляет все связанные vectors. `metadata.recording_id` не требуется, но допустим для явной ссылки UI.

### Metadata allowlist

- Общее: title или display label, если необходимы для citation.
- Transcript: `segment_index`, `speaker_label`, optional `meeting_at`, `calendar_event_id`.
- Minutes/decision/action: source segment UUIDs, optional `generated_by`, `origin`, `review_status`, `edited`, `needs_review`; rejected items не индексируются.
- Общее для mock transcripts: `mock_transcript=true`; такие результаты сохраняют DEMO origin.
- Action: `due_date` ISO date, исходный `due_text`, `assignee` как неподтвержденный display text, `timezone` только если она действительно известна.
- Нельзя: access tokens, credentials, cookies, storage keys, signed URLs, audio, consent details, полные тексты других segments, непроверенные provider payloads.

Qdrant payload содержит references/timestamps/hash/allowlisted metadata, но не `content`. Основной текст для ответа повторно читается из PostgreSQL.

## 5. Index lifecycle и consistency

1. Producer сохраняет источник в PostgreSQL; RC8 hooks создают semantic job в той же transaction.
2. `semantic_index_jobs` хранит UPSERT/DELETE, organization/owner/source_type/source_id, attempts, lease/next_attempt и timestamps.
3. Indexer читает готовый источник owner-scoped, строит bounded batches только одного tenant/owner, вычисляет hashes и пропускает unchanged documents.
4. Embeddings выполняются bounded batches с отдельным daily budget; OAuth не расходует embedding budget. Каждая HTTP attempt, включая 401/transient retry, расходует одну попытку.
5. Upsert использует stable point IDs. Измененный decision получает новый hash, но сохраняет `item_id`, поэтому не создает duplicate.
6. DELETE recording создает одну DELETE job по recording ID; store удаляет segments/minutes/decisions/actions только этого owner.
7. Полный reconciliation сверяет PostgreSQL и Qdrant: missing/stale upsert, orphaned delete. Rebuild выполняется per owner bounded batches.
8. После PostgreSQL delete stale vector может существовать до worker run, но RC7 обязан отбросить его при свежем owner-scoped read. Восстановление из backup завершается reconciliation.

`SemanticMemoryService` уже реализует unchanged skip, changed upsert, source filters, delete/rebuild и counters. Empty `source_ids=set()` — no-op, `None` — удаление всех sources только указанного owner.

## 6. Transcription worker decision

- Отдельный процесс/container `python -m copilot_api.transcription worker`; FastAPI не загружает модель и не обрабатывает аудио.
- PostgreSQL queue: `FOR UPDATE SKIP LOCKED`, lease heartbeat/expiration, `next_attempt_at`, exponential bounded backoff + jitter, max attempts, safe error codes.
- Один heavy job на worker по умолчанию; concurrency ограничена config и CPU/RAM. Graceful SIGTERM возвращает lease/job для повторного claim. После restart expired lease восстанавливается, result writes идемпотентны.
- Cancel проверяется между stages/chunks/segments и во время ffmpeg; отмена не помечается READY и не индексируется.
- Mock/cloud orchestration может работать на VPS только после resource review. faster-whisper и веса не устанавливаются/не скачиваются неявно.
- Отдельный compute node использует узкий internal API/service credential, HTTPS/TLS validation, short-lived single-purpose file URLs и не получает PostgreSQL/network access к внутренней БД.
- CI: backend test image должен содержать pinned ffmpeg, иначе 7 media tests будут явно skipped, а не подтвержденными. Это не повод отключать остальные RC8 tests.

## 7. Проверки контракта

- Mock HTTP: OAuth reuse, response index ordering, batching, dimension mismatch, 401/429/5xx retry, separate budget и bounded concurrency.
- Отдельные processes с общим persistent budget: ровно limit успешных attempts; corruption/restart fail closed.
- Disposable Qdrant: real Query/Scroll schemas, collection/index creation, stable upsert, search/source filters, delete, pagination, dimension mismatch, no cross-tenant/owner results.
- RC8 PostgreSQL: lease races, retry/cancel/restart, transaction atomicity, stable segment/item IDs, no ready partial data.
- RC6/RC8: transcript timestamps, all source types, changed minutes/action, recording delete, orphan reconcile и backfill.
- Все synthetic/mock проверки не являются live confirmation GigaChat Embeddings или STT.
