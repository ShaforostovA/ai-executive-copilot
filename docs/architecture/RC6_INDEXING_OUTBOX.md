# RC6 indexing outbox — независимый persistence contract

Дата: 14.12.2026. Статус: mock repository + worker, **без Alembic migration и durable PostgreSQL queue**. PostgreSQL implementation ожидает согласованный RC8 head `rc8_20261214_0001`, затем создается `rc6_20261214_0001`.

## 1. Job model

`IndexingJobRepository` и `IndexingJob` описывают:

- `organization_id`, `owner_id`, `source_type`, `source_id`;
- `operation = UPSERT | DELETE`, `content_hash`, `generation`;
- `QUEUED | LEASED | RETRY | SUCCEEDED | FAILED`;
- `attempts`, `max_attempts`, `next_attempt_at`;
- `lease_owner`, `lease_until`, `created_at`, `updated_at`.

`InMemoryIndexingJobRepository` реализует idempotent enqueue, active-job coalescing, lease/heartbeat, expired lease recovery и owner-isolated source keys. PostgreSQL implementation должна использовать `FOR UPDATE SKIP LOCKED`, уникальные active constraints и те же generation semantics.

## 2. Generation и удаление

На новую измененную UPSERT/DELETE задачу generation увеличивается. Повтор той же операции с тем же `content_hash` не создает duplicate job и не увеличивает generation. DELETE имеет приоритет через новую generation.

Worker проверяет generation/lease до обработки и после нее:

- stale result не завершает текущую задачу;
- stale UPSERT при последующем DELETE получает компенсирующий DELETE;
- stale UPSERT при более новом UPSERT не удаляет vector новой версии;
- финальное состояние удаленной записи не восстанавливается запоздавшим worker.

`IndexingWorker` поддерживает bounded attempts, exponential backoff, lease recovery и явные STALE/RETRY/FAILED/SUCCEEDED outcomes. Тест с блокирующим stale UPSERT подтверждает, что после последующего DELETE vector остается удаленным.

## 3. Будущая PostgreSQL transaction

После RC8 persistence:

- `READY` и соответствующая semantic UPSERT job пишутся в одной transaction;
- удаление записи и owner-scoped semantic DELETE job пишутся в одной transaction;
- RC8 не вызывает Qdrant напрямую;
- worker читает PostgreSQL source of truth, а не payload старого события;
- full regeneration выполняет DELETE+UPSERT по `recording_id`, обычное редактирование сохраняет segment IDs;
- backfill и reconciliation создают недостающие jobs и убирают orphan vectors.

Новые migrations не создаются до фактического RC8 head и повторной сверки graph в Issue #13.

## 4. In-memory conversation retention

`InMemoryConversationRepository` теперь ограничивает:

- число conversations через `assistant_max_conversations`;
- число сообщений через `assistant_max_messages_per_conversation`;
- TTL через `assistant_conversation_ttl_seconds`.

Старые conversations удаляются по `updated_at`; переполнение вытесняет least-recently-updated. Owner/organization проверяются на каждом get/append, вытесненный/просроченный conversation возвращает 404. Persistent history по-прежнему отсутствует и `history_persisted=false`.
