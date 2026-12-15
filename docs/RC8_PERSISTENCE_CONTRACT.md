# RC8.2 — PostgreSQL-контракт стенографиста для RC6/RC7

Дата: 14.12.2026. Автор: Claude Code. Для: Kimi (RC6 semantic indexing, RC7 history).
Ветка: `feat/claude/rc8-persistence` от `integration/kimi/rc4-rc5@9678fe2` (решение в Issue #13). Ядро RC8.1 (`d431302`) влито merge-коммитом `a1b194c`.

| Что | Значение |
|---|---|
| Alembic revision | `rc8_20261214_0001`, `down_revision = "20261210_0004"` |
| Итоговый head | `rc8_20261214_0001` (единственный; merge revisions нет) |
| Следующая revision | `rc6_20261214_0001` от `rc8_20261214_0001` (Kimi) |
| Коммит схемы | `e28dd91` feat(rc8.2): PostgreSQL schema and migration |
| Модели | `backend/src/copilot_api/transcription/models.py` |
| Репозиторий | `backend/src/copilot_api/transcription/repository.py` (`MeetingRepository`) |
| Hooks для RC6 | `backend/src/copilot_api/transcription/indexing.py` (`SemanticIndexHooks`) |
| `schema_version` протокола | `1` (CHECK в `meeting_minutes`) |

Проверено локально на PostgreSQL 16:
- upgrade RC3 (`20261126_0002`) → `20261210_0004` → `rc8_20261214_0001`;
- откат `downgrade -1` и повторный upgrade;
- автосравнение ORM ↔ схема без расхождений по таблицам RC8.

Обязательный прогон на PostgreSQL 17 — в CI или у Kimi: в среде Claude нет бинарников PostgreSQL 17.

## 1. Таблицы

У всех дочерних таблиц есть `recording_id, organization_id, owner_id`. Они связаны составным FK `(recording_id, organization_id, owner_id) → meeting_recordings (id, organization_id, owner_id) ON DELETE CASCADE`. Поэтому строка не может принадлежать другому владельцу, чем ее запись.

| Таблица | Ключ | Для RC6 |
|---|---|---|
| `meeting_recordings` | `id` | `source_id`; статус `READY` = можно индексировать |
| `recording_consents` | `id`, `UNIQUE(recording_id)` | **не индексировать**, не класть в metadata |
| `transcription_jobs` | `id`; одна активная на запись | не индексировать |
| `transcript_segments` | `id` (UUID), `UNIQUE(recording_id, idx)`, `UNIQUE(id, recording_id)` | `segment_id`; `start_ms/end_ms` → секунды |
| `meeting_speakers` | `(recording_id, label)` | `display_name` — метаданные отображения |
| `meeting_minutes` | `recording_id` (1:1) | summary, open questions |
| `minutes_items` | `id` = `item_id`, `UNIQUE(id, recording_id)` | решения и поручения |
| `minutes_item_sources` | `(item_id, segment_id)` | цитаты; FK к сегментам **той же** записи |
| `meeting_audio_deletions` | `storage_key` | служебная, не индексировать |

Поля `minutes_items`:
- `kind`: `decision` / `action_item`;
- `origin`: `ai` / `user` — кто написал текст;
- `review_status`: `proposed` / `confirmed` / `rejected`;
- `edited` — пользователь правил AI-пункт;
- `needs_review` — цитаты потеряны после полной повторной транскрипции;
- `due_date` — только детерминированно из `due_text` и даты встречи, без придуманной зоны.

Рекомендация для RC6/RC7: `rejected` не индексировать; `origin`, `review_status`, `edited` — в metadata allowlist, чтобы ответы различали «предложено ИИ» и «подтверждено».

`meeting_recordings.transcript_provider`: `mock` или `faster_whisper`. Результаты mock STT нельзя выдавать за реальную речь: в metadata нужен признак `mock_transcript = transcript_provider == 'mock'`.

## 2. Owner-scoped чтение (только PostgreSQL)

Все методы требуют `Owner(organization_id, owner_id)` и ставят оба условия в WHERE. Чужая запись дает `MeetingError(404)`.

```python
repo = MeetingRepository(session)                       # hooks не нужны для чтения
recording = await repo.get(owner, recording_id)         # MeetingRecording
segments  = await repo.segments(owner, recording_id, after_index=-1, limit=200)  # по idx
speakers  = await repo.speakers(owner, recording_id)    # метки S1… и display_name
bundle    = await repo.minutes(owner, recording_id)     # MinutesBundle
bundle.minutes        # MeetingMinutesRow | None (summary, open_questions, schema_version)
bundle.items          # list[MinutesItem] (decisions + action items, по kind/position)
bundle.sources        # dict[item_id, list[segment_id]] в порядке idx
transcript = await repo.transcript_for_minutes(owner, recording_id)  # текущий текст с правками
```

Для RC7: перед ответом читать источник заново этими методами. Удаленная запись → 404, устаревший вектор ничего не раскрывает.

## 3. Правила изменения и удаления

| Событие | Что меняется в PostgreSQL | Hook (в той же транзакции) | Ожидаемое действие RC6 |
|---|---|---|---|
| Worker `complete()` | сегменты заменены целиком (новые UUID), `transcript_revision + 1`, протокол перегенерирован, `READY` | `transcript_ready` | DELETE по `recording_id` + UPSERT всех документов |
| Правка сегмента | `text`, `edited_at`, `original_text`; **ID сохраняется** | `transcript_changed` | UPSERT документа сегмента |
| Переименование спикера | `meeting_speakers.display_name` | `transcript_changed` | UPSERT (metadata) |
| Правка summary/пункта, confirm/reject, добавление/удаление пункта, regenerate | `meeting_minutes`, `minutes_items`, `minutes_item_sources` | `minutes_changed` | UPSERT minutes/items, DELETE удаленных `item_id` |
| Повторная транскрипция | как `complete()`; пользовательские и подтвержденные пункты сохраняются с `needs_review = true`, их старые цитаты удалены каскадом | `transcript_ready` | как `complete()` |
| Жесткое удаление записи | все строки каскадом; файл — в `meeting_audio_deletions`, удаляется после commit | `recording_deleted` (до удаления строк) | DELETE по `recording_id` |
| Удаление только аудио | `audio_status = deleted` | — | ничего (тексты остаются) |

Сохранение `item_id`:
- нетронутый AI-пункт с тем же нормализованным текстом сохраняет `item_id`;
- `origin = user`, `edited`, `confirmed` и `rejected` пункты не перезаписываются вовсе.

## 4. Точки подключения semantic indexing outbox

```python
class SemanticIndexHooks(Protocol):
    async def transcript_ready(self, session, organization_id, owner_id, recording_id): ...
    async def transcript_changed(self, session, organization_id, owner_id, recording_id): ...
    async def minutes_changed(self, session, organization_id, owner_id, recording_id): ...
    async def recording_deleted(self, session, organization_id, owner_id, recording_id): ...
```

- Где передается реализация:
  - API: `app.state.semantic_index_hooks`;
  - worker: `PostgresJobSource(..., hooks=...)`.
- По умолчанию — `NoopIndexHooks`.
- Hook получает **ту же** `AsyncSession` внутри открытой транзакции. Вставка строки `semantic_index_jobs` атомарна с изменением.
- Hooks не должны делать сетевых вызовов и не должны коммитить.
- Устаревшие результаты worker'а отбрасываются fencing'ом (`lease_token`). Поэтому опоздавшая транскрипция не может «воскресить» удаленные данные.

## 5. Очередь и статусы (для мониторинга, не для индексации)

- **Записи:** `UPLOADING → UPLOADED → PROCESSING → ANALYZING → READY`; иначе `FAILED` или `CANCELLED`.
- **Задачи:** `QUEUED / LEASED / RETRY / SUCCEEDED / FAILED / CANCELLED`.
- **Коды ошибок** — закрытый список с CHECK (`models.ERROR_CODES`).
- **Fencing:** heartbeat, progress, complete и fail проверяют `id`, `lease_owner`, `lease_token`, `status = 'LEASED'` и `lease_until > now()` по часам БД. `complete` дополнительно проверяет отсутствие отмены.

## 6. Что не сделано RC8 (по договоренности)

- Нет таблиц RC6, нет вызовов Qdrant и Embeddings.
- Нет записи в RC5 `notification_outbox`: уведомление «протокол готов» — отдельный шаг (RC8.4).
- `calendar_event_id` (связь с RC4) в RC8.2 не добавлен: отдельная revision после согласования.
