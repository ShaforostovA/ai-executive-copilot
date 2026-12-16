# RC6 Semantic Memory — Qdrant и embeddings

Статус: integrated providers, mail/calendar/RC8 source mappers, on-demand reconciliation, authorized semantic search/RAG API и PostgreSQL outbox/history в `integration/kimi/rc6-rc8`. Production Qdrant deployment и real embedding calls не выполнялись. PostgreSQL остается источником истины. Контракт RC8 — `docs/architecture/RC6_RC8_INDEXING_CONTRACT.md`, RC7 — `docs/architecture/RC7_DIALOGUE_ASSISTANT.md`.

## 1. Цели и границы

RC6 должен индексировать существующие mail/calendar sources, выполнять tenant-safe semantic search и source filters, обновлять/удалять vectors и восстанавливать index из PostgreSQL. Не создавать второй независимый источник содержимого и не менять auth/tenant semantics.

Общие models/Alembic/public API откладываются до стабилизации RC4+RC5. Новый external service не включается без отдельного решения владельца и resource review.

## 2. Qdrant deployment decision

Рекомендуемый вариант при необходимости векторного поиска — один Qdrant instance с одной collection и payload-based multitenancy. [Qdrant multitenancy](https://qdrant.tech/documentation/manage-data/multitenancy/) рекомендует payload partition для многих небольших tenants и keyword tenant index с `is_tenant=true`.

Не создавать collection на каждого пользователя: resource overhead слишком высок. Для большого tenant можно позже рассмотреть dedicated shard/collection после threat/capacity review.

Resource profile для будущего VPS:

- Docker memory limit первоначально не более 512 MiB и отдельный disk budget;
- bounded batches, small `limit`, on-disk vectors при storage-optimized режиме;
- optimizer CPU/threads ограничены; quantization только после recall tests;
- PostgreSQL backups остаются обязательными, Qdrant index rebuildable;
- текущий VPS уже имеет 2.25 GiB application limits, поэтому Qdrant нельзя добавить без свободного RAM/disk.

См. [Qdrant resource optimization](https://qdrant.tech/documentation/faq/database-optimization/): on-disk vectors, smaller batches и Docker limits уменьшают contention, но не заменяют capacity test.

## 3. Embedding providers

| Вариант | Преимущества | Ограничения |
|---|---|---|
| GigaChat `POST /v1/embeddings` | Нет локального model runtime; managed embeddings | Отдельная оплата, network/data boundary, rate limits |
| `Embeddings` / `Embeddings-2` | Официально поддерживаемые managed models | Нужен quality/cost benchmark на русских деловых текстах |
| `EmbeddingsGigaR` | Больший context и query instructions | Та же отдельная стоимость; instructions только по официальному сценарию |
| Local `intfloat/multilingual-e5-small` | Offline, 384 dimensions, multilingual/Russian potential | CPU/RAM/model download, нужен recall benchmark и license review |

Официальный GigaChat contract: [embeddings guide](https://developers.sber.ru/docs/ru/gigachat/guides/embeddings) и [POST embeddings](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-embeddings). Response `data[].index` должен использоваться для восстановления порядка input. Модель и dimension фиксируются в config/index metadata; смена модели требует rebuild.

**TLS certificate validation всегда включена.** Не использовать встречающийся в примерах `verify_ssl_certs=False`. GigaChat credentials не попадают в Qdrant payload/logs. Реальные embeddings не вызывались.

`multilingual-e5-small` выбран предварительным optional candidate по synthetic benchmark, не production dependency. Model name/revision/dimension/index schema входят в fingerprint; несовместимые embeddings не смешиваются, смена модели требует новую collection и rebuild. `SentenceTransformerEmbeddingWorker` загружает локальные веса лениво, downloads по умолчанию запрещены, E5 запрещен в production settings. Реальный held-out quality/capacity acceptance остается отдельной задачей.

## 4. Data model и tenant isolation

Stable point identity:

```text
UUIDv5(namespace, organization_id:owner_id:percent_encoded(source_type:source_id:segment_id))
```

Payload только необходимый:

- `organization_id`, `owner_id` — обязательные keyword fields;
- `source_id`, `source_type`, `content_hash`, `created_at`, `updated_at`, `schema_version`;
- optional `segment_id`, `start_time`, `end_time` и allowlisted `metadata` для transcript/citations;
- no access tokens, integration href, app passwords или cookies.

Каждый search и delete обязан содержать tenant+owner filters. Source filter добавляется к ним, а не заменяет их. `organization_id`/`owner_id` приходят только из server principal. Нельзя принимать tenant из search JSON.

Планируемые Qdrant indexes: keyword `organization_id` с tenant semantics, keyword `owner_id`, `source_type` и `source_id`. Все repository/provider tests обязаны доказывать отсутствие cross-tenant и cross-owner results.

## 5. Index lifecycle

1. Читать SourceMessage/Calendar source из PostgreSQL в owner-scoped batch.
2. Нормализовать title/content/time в `SemanticDocument`.
3. Получить indexed content hashes; не вызывать embeddings для unchanged source.
4. Вызвать `EmbeddingProvider` bounded batch для new/changed only.
5. Проверить dimension/count/index order и выполнить upsert по stable point ID.
6. При changed content тот же ID перезаписывает vector, без duplicates.
7. При deleted/revoked policy source удалить соответствующие vectors owner-scoped.
8. Периодически сверять PostgreSQL/Qdrant и восстанавливать missing/stale vectors.

Qdrant может быть временно недоступен без потери source of truth. Failure не должен откатывать уже сохраненное mail/calendar content. Для production consistency после RC4+RC5 можно рассмотреть отдельный indexing outbox, но migration/API design откладывается и координируется через Issue.

## 6. Rebuild и удаление

- Rebuild выполняется per tenant/owner bounded batches, без global lock всего приложения.
- Удаление source удаляет только его points; revoke/unlink semantics не меняются неявно.
- При смене embedding model/dimension создается новая collection и выполняется controlled backfill; старая не удаляется до проверки.
- При потере Qdrant index создается заново из PostgreSQL. Restore PostgreSQL не считается готовым, пока reconciliation не завершен.

## 7. Реализованные abstractions

Изолированные компоненты без production wiring:

- `EmbeddingProvider`: dimension + async batch embed;
- `GigaChatEmbeddingProvider`: existing OAuth reuse, `data[].index` ordering, batch/dimension validation, bounded 401/transient retry, concurrency и отдельный per-HTTP-attempt embedding budget;
- `InMemoryEmbeddingBudget` и `FileEmbeddingBudget`: development и persistent cross-process fail-closed modes;
- `VectorStore`: upsert/search/content_hashes/delete;
- `QdrantVectorStore`: collection/dimension/index management, stable UUIDv5 IDs, mandatory owner filters, Query/Scroll pagination, bounded retry/concurrency;
- `SemanticDocument`/`SemanticResult`: schema v1, source references и RC8 segment/timecode metadata;
- `SemanticMemoryService`: incremental index, source-filtered search, delete/rebuild и `IndexingMetrics`;
- `MockEmbeddingProvider` и `InMemoryVectorStore`: deterministic local tests, dimension validation и tenant/owner filters.

Они подключены к FastAPI как optional development/test candidate; production defaults выключены. Реальные GigaChat Embeddings не вызывались; Qdrant проверяется только отдельным disposable Docker container с synthetic vectors. Добавлены mail/calendar/RC8 mappers, PostgreSQL outbox/worker, persistent history и public search/RAG API. Production deployment остается отдельным этапом после CI и acceptance.

## 8. Обязательные checks перед RC6 implementation

- Russian retrieval quality benchmark и threshold; semantic results не выдавать за AI facts.
- Tenant/owner isolation, source filters, dimension mismatch и response index ordering.
- Repeat unchanged без embedding calls; changed upsert; delete/rebuild/reconcile.
- AI/embedding budget, persistent acceptance limit для real calls и zero real calls в CI.
- RAM/disk/optimizer benchmarks на VPS-equivalent resources.
- TLS validation и secret/log scans.
- Полный RC4+RC5 regression до введения общих migrations/API.


## 9. Source mappers и on-demand orchestration

`PostgresSemanticSourceRepository` читает `SourceMessage` только с organization/owner predicates и дополняет calendar content фактическими start/end/timezone/location/status из `CalendarEventRecord`. Нормализация Unicode/whitespace, bounded segmentation и canonical SHA-256 реализованы в `semantic/sources.py`.

`SemanticIndexingService` выполняет явный incremental/rebuild, orphan cleanup и bounded batches с per-owner local lock. RC8 producer changes дополнительно используют durable PostgreSQL outbox из `rc6_20261214_0001`; optional worker обрабатывает jobs с retry/lease/fencing. Heartbeat продление длительной embedding задачи и автоматический periodic backfill остаются hardening задачами.

`POST /semantic/index` запускает orchestration вручную. `POST /semantic/search` сначала получает candidates, затем повторно загружает PostgreSQL sources и принимает только совпадающие content hashes. Удаленные/измененные/unauthorized documents исключаются. Qdrant content не используется для authorization или response snippets.

Russian pipeline benchmark и ограничения mock quality задокументированы в `docs/SEMANTIC_RETRIEVAL_BENCHMARK.md`.
