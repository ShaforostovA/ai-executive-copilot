# RC8 → следующий этап Claude: PostgreSQL и совместимость с RC6

Дата: 14.12.2026. Основание: review `66e7f1dd88e4911d0a95d23a3f1b6cb94bda6dfc`, Draft !43/!44 и Issue #13. Это handoff, не изменение рабочих веток Claude и не подтверждение повторного запуска RC8 tests Kimi.

## 1. Результат review

Изолированное ядро совместимо с backend и пригодно как основа RC8.2: provider/mock/faster-whisper разделены, модель загружается лениво без неявного download, ffmpeg вызывается без shell с protocol whitelist/timeout/cancellation, worker ограничен одной heavy job, minutes grounding требует source segments, speakers анонимны и voice embeddings не создаются.

До merge необходимо сохранить эти свойства и выполнить полный RC8 suite на integration base. Отчет Claude о 62 RC8 tests и ffmpeg benchmark не повторялся Kimi и не считается независимо подтвержденным.

Блокирующих причин переписывать ядро не выявлено. Обязательные уточнения относятся к persistence/integration, а не к переписыванию provider/pipeline.

## 2. RC8.2 — конкретные задачи

1. Ответвиться только от актуального RC4+RC5 integration с одним head `20261210_0004`; не использовать старые heads RC3/RC4/RC5. Предлагаемый первый revision `rc8_20261214_0001`; перед публикацией сверить graph в Issue #13.
2. Добавить таблицы из `MEETING_TRANSCRIPTION.md` с уточнениями `RC6_RC8_INDEXING_CONTRACT.md`: stable segment UUID, decision/action `item_id`, owner predicates, checks/uniques, timestamps и bounded error codes.
3. Реализовать PostgreSQL `JobSource` через `FOR UPDATE SKIP LOCKED`, lease expiration/recovery, bounded retry/backoff, cancellation и idempotent complete/fail. Не менять RC5 notification worker/outbox.
4. Завершать `READY` в той же transaction, что сохранение transcript/minutes. Incomplete/cancelled/retry записи не выдавать как готовые.
5. Добавить upload/consent/storage/delete API по существующему proposed contract. Проверять organization/owner на каждом repository read/delete, включая audio и conversation-like nested resources.
6. Hard delete recording удаляет PostgreSQL/audio/notification jobs по политике. До появления RC6 outbox не вызывать Qdrant и не создавать самостоятельную vector table.
7. Подключить worker отдельной командой/container profile с CPU/RAM limits. Не добавлять faster-whisper/model weights в обязательный backend/VPS image.
8. Добавить ffmpeg в CI test image или явно зафиксировать media skips; нельзя представлять skipped media tests как PASS.

## 3. Поля для будущего semantic mapper

- `source_id = str(meeting_recordings.id)` для transcript/minutes/decision/action.
- `segment_id = str(transcript_segments.id)` для transcript; `item_id` для decision/action; null для whole minutes.
- `start_time = start_ms / 1000`, `end_time = end_ms / 1000`.
- `created_at/updated_at` — aware source timestamps, не время indexer.
- `source_type`: `transcript_segment`, `meeting_minutes`, `meeting_decision`, `meeting_action_item`.
- `metadata`: только allowlisted source references/timecodes/due fields; не audio/storage/consent/secrets.
- `content_hash`: SHA-256 canonical indexing input; regenerate без изменений не вызывает embeddings.

При regenerate сохранять `item_id` неизменного решения/поручения. При hard delete одного recording ID RC6 сможет удалить все связанные vectors одной операцией.

## 4. RC6 persistence handoff (после RC8 schema)

Kimi отдельным MR добавит `semantic_index_jobs` после RC8 migration, backfill и indexing worker. Затем Claude добавляет только producer hooks в READY/delete transactions; producer interface и точный SQL принадлежат RC6. Не дублировать RC5 notification outbox и не использовать Telegram для indexing events.

До RC7 любой semantic hit повторно проверяется в PostgreSQL с owner filters. Stale Qdrant vector после delete не должен приводить к показу содержимого.

## 5. Acceptance для RC8.2

- Clean/RC4+RC5 upgrade и downgrade/upgrade на disposable PostgreSQL, один Alembic head.
- Concurrent claims одной job, lease expiry/restart, SIGTERM, cancel во время ffmpeg, retry exhaustion и idempotent completion.
- Stable segment/item IDs при repeat/regenerate; no partial READY; all-day/date/timezone не выдумываются.
- Upload/content validation, consent, owner isolation, delete audio/record, no sensitive logs.
- Полный backend unit + все integration files, frontend Vitest, Playwright desktop/mobile, Docker builds и Compose.
- Mock STT/GigaChat только; реальные аудио/API не использовать без отдельного владельческого acceptance.

Общий контракт: `docs/architecture/RC6_RC8_INDEXING_CONTRACT.md`. RC7 citations/timecodes: `docs/architecture/RC7_DIALOGUE_ASSISTANT.md`.
