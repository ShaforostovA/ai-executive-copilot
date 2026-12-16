# RC6 indexing outbox и persistent assistant history

Дата: 15.12.2026. Статус: PostgreSQL implementation в `integration/kimi/rc6-rc8`, revision `rc6_20261214_0001` после `rc8_20261214_0001`. Background worker default disabled и включается `COPILOT_SEMANTIC_INDEX_WORKER_ENABLED=true`.

## 1. Job model и PostgreSQL guarantees

`IndexingJobRepository` и `IndexingJob` описывают:

- `organization_id`, `owner_id`, `source_type`, `source_id`;
- `operation = UPSERT | DELETE`, `content_hash`, `generation`;
- `QUEUED | LEASED | RETRY | SUCCEEDED | FAILED`;
- `attempts`, `max_attempts`, `next_attempt_at`;
- `lease_owner`, `lease_until`, `created_at`, `updated_at`.

`semantic_source_generations` хранит текущую generation каждого owner/source. `semantic_index_jobs` имеет partial unique index для одной active задачи на source. `PostgresIndexingJobRepository` использует atomic generation UPSERT, `FOR UPDATE SKIP LOCKED`, lease owner/generation fencing, bounded attempts, exponential backoff и expired lease recovery.

Dedicated worker использует transaction-per-operation и уникальный lease owner ID. Это исключает удержание row locks read transaction между `is_current()` и `complete()`. RC8 hooks наоборот присоединяются к уже открытой transaction вызывающего repository и не коммитят её самостоятельно.

## 2. Атомарность RC8 и content versions

`transcript_ready`, `transcript_changed`, `minutes_changed` и `recording_deleted` создают job в той же `AsyncSession` и PostgreSQL transaction, что изменение RC8. Rollback изменения откатывает и outbox job. RC8 не вызывает Qdrant напрямую.

Все события одной записи используют job `source_type=meeting_recording`, `source_id=recording_id`, поэтому UPSERT и DELETE имеют общую generation sequence. Job hash вычисляется по hashes всех актуальных semantic documents: редактирование summary/items/speakers создает новую версию даже если `recording.updated_at` не изменился.

`PostgresMeetingSemanticSourceRepository` читает только `READY` recordings текущего organization/owner. Он маппит transcript segments, minutes, decisions и action items, сохраняет segment/item IDs и timecodes. `rejected` items исключаются. `transcript_provider=mock` преобразуется в `metadata.mock_transcript=true`; synthetic transcript не выдается за LIVE.

Обработка UPSERT делает DELETE+UPSERT по recording ID, чтобы удалить orphan segments/items после полной регенерации. Обычное редактирование сохраняет stable segment/item IDs.

## 3. Generation, retry и удаление

На новую измененную UPSERT/DELETE задачу generation увеличивается. Повтор той же операции с тем же `content_hash` не создает duplicate job и не увеличивает generation. DELETE получает новую generation.

Worker проверяет generation/lease до обработки и после нее:

- stale result не завершает текущую задачу;
- stale UPSERT при последующем DELETE получает компенсирующий DELETE;
- stale UPSERT при более новом UPSERT не удаляет vector новой версии;
- финальное состояние удаленной записи не восстанавливается запоздавшим worker.

Временные Qdrant/GigaChat failures преобразуются в retry/backoff; остальные failures получают FAILED. PostgreSQL integration tests покрывают concurrent `SKIP LOCKED` claims, expired lease recovery, rollback atomicity, real RC8 worker processing и блокирующую deletion race. Heartbeat contract реализован в repository; автоматическое продление lease длительной embedding задачи остается отдельным hardening пунктом, fencing и recovery сохраняются.

Qdrant side effects не входят в PostgreSQL transaction. Гарантия — at-least-once processing с idempotent point IDs и компенсацией, а не распределенная exactly-once transaction. Fresh PostgreSQL reads дополнительно отбрасывают stale/unauthorized vectors при search/RAG.

## 4. Backfill и reconciliation

Явный `POST /semantic/index` выполняет per-owner incremental/rebuild, удаляет orphan vectors и восстанавливает missing/changed documents из PostgreSQL. Qdrant остается rebuildable индексом. Автоматический периодический backfill всех sources в outbox не заявляется; восстановление индекса выполняется явной reconciliation командой.

## 5. Persistent assistant history

`assistant_conversations` и `assistant_messages` хранят history и JSONB citations в PostgreSQL mode. Каждый get/append содержит organization/owner predicates; чужой conversation возвращает `ConversationNotFoundError` и HTTP 404.

- TTL вычисляется от последнего message; просроченный conversation недоступен.
- `assistant_max_conversations` ограничивает число conversations **на владельца** и вытесняет least-recently-updated.
- `assistant_max_messages_per_conversation` ограничивает retained messages.
- Citations сохраняют конкретный document `source_type`, segment/item ID и optional transcript timecodes.
- `history_persisted=true` только для PostgreSQL repository. Demo in-memory repository возвращает `false`.

Integration tests проверяют retention, isolation, JSONB timecodes и RC6 downgrade/upgrade с сохранением существующих users/source messages/analysis results.
