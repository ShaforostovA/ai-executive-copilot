# RC8 — API-контракт AI-стенографиста (предложение)

Статус: **проект**, endpoints не реализованы, router не подключен. Схемы ответов — `backend/src/copilot_api/transcription/schemas.py`, они проверяются тестами `tests/test_rc8_transcription.py`. Общий `docs/API_CONTRACT.md` дополняется только после реализации RC8.2 и согласования с Kimi.

Общие правила — как у существующего API:
- префикс `/api/v1`;
- серверная сессия (cookie) и проверка Origin/CSRF для изменяющих запросов;
- владелец берется только из сессии;
- ошибки — общий формат `docs/API_CONTRACT.md`.

Все ресурсы видны только владельцу записи: чужой `recording_id` → `404`.

## 1. Возможности

`GET /api/v1/meetings/capabilities` → 200 `CapabilitiesView`

```json
{
  "enabled": true,
  "provider": "salute_speech",
  "formats": ["wav", "mp3", "m4a", "ogg", "flac", "webm"],
  "max_upload_mb": 200,
  "max_duration_minutes": 180,
  "diarization": true,
  "audio_leaves_infrastructure": true,
  "processor": "ПАО Сбербанк (SaluteSpeech)",
  "audio_retention_hours": 0
}
```

`processor` и `audio_retention_hours` выводятся в тексте согласия перед загрузкой. При `enabled = false` UI показывает «Стенографист не включен», загрузка → `503`.

## 2. Загрузка записи

> RC8.2 предлагает заменить multipart двухшаговой потоковой загрузкой: `POST` метаданных и согласия, затем `PUT …/content` с телом файла. Причина: лимит размера должен проверяться до приема тела. Подробности — `docs/architecture/RC8_2_IMPLEMENTATION_PLAN.md` §6, решение — в Issue #13. До решения ниже остается вариант RC8.0.

`POST /api/v1/meetings/recordings` — `multipart/form-data`: часть `file` + поля `RecordingCreate`:

| Поле | Тип | Обязательно | Примечание |
|---|---|---|---|
| `file` | бинарный | да | WAV, MP3, M4A, OGG, FLAC, WebM; формат определяется по содержимому |
| `title` | строка 1–200 | да | |
| `meeting_at` | дата-время с часовым поясом | нет | для разрешения сроков «до 12.12» |
| `language` | `ru` \| `en` | нет, `ru` | |
| `diarize` | bool | нет, `true` | |
| `expected_speakers` | 1–20 | нет | подсказка движку |
| `calendar_event_id` | UUID | нет | событие RC4 владельца, иначе `422` |
| `consent_confirmed` | bool | да, только `true` | участники уведомлены и согласны |

→ `202` `RecordingView` со статусом `UPLOADED`, этап `QUEUED`.

Ошибки:

| Код | `code` / причина |
|---|---|
| 413 | `file_too_large` |
| 415 | `unsupported_format`, `format_mismatch` |
| 422 | `empty_file`, `consent_required`, неверные поля |
| 409 | `active_job_exists` — у владельца уже есть запись в обработке |
| 429 | лимит загрузок |
| 503 | стенографист выключен, `storage_full` |

## 3. Список и статус

- `GET /api/v1/meetings/recordings?limit=20&cursor=…` → 200 `{ "items": RecordingView[], "next_cursor": string | null }`, новые первыми.
- `GET /api/v1/meetings/recordings/{recording_id}` → 200 `RecordingView`:

```json
{
  "recording_id": "8a0e1f4e-0c5c-4cc2-9a3e-2f3b7d0c1a11",
  "title": "Еженедельное совещание",
  "file_name": "meeting.m4a",
  "audio_format": "m4a",
  "size_bytes": 18500000,
  "duration_seconds": 3720.4,
  "meeting_at": "2026-12-10T10:00:00+05:00",
  "status": "PROCESSING",
  "stage": "TRANSCRIBING",
  "progress_percent": 45,
  "error": null,
  "provider": "salute_speech",
  "audio_retained_until": null,
  "created_at": "2026-12-10T12:01:00Z",
  "updated_at": "2026-12-10T12:09:30Z"
}
```

Статусы: `UPLOADED → PROCESSING → ANALYZING → READY`; иначе `FAILED` (поле `error`: `unsupported_format`, `too_long`, `no_audio`, `media_timeout`, `engine_unavailable`, `insufficient_storage`, `timeout`, `ai_limit`, `unknown`) или `CANCELLED`.

Коды ошибок (RC8.1 review): `media_timeout` — ffmpeg/ffprobe не уложились в лимит, файл считается испорченным или враждебным, повтора нет; `insufficient_storage` — на томе worker недостаточно места, задача повторяется позже, в `FAILED` попадает только после исчерпания попыток; `engine_unavailable` при нехватке памяти (в том числе CUDA) тоже повторяется. Внутренний код `result_store_failed` (сбой записи результата) клиенту не показывается: задача возвращается в очередь.

Предупреждения результата (`warnings`, массив строк без текста записи): `chunk_speakers_dropped`, `overlapping_speech`, `diarization_failed`, `diarization_unavailable`, `minutes_failed`, `minutes_invalid`, `asr_hallucinations_filtered` (удалены типичные галлюцинации Whisper: титры субтитров, текст на тишине, циклы повторов), `minutes_items_unsupported` (решения/поручения без опоры на цитируемые фрагменты удалены), `minutes_assignee_unsupported`, `minutes_due_date_adjusted` (дата срока пересчитана из формулировки или очищена).

Этапы `stage`: `QUEUED`, `PROBING`, `TRANSCODING`, `TRANSCRIBING`, `DIARIZING`, `EXTRACTING_MINUTES`, `DONE`.

Клиент опрашивает статус каждые 5–10 с, пока статус не финальный.

- `POST /api/v1/meetings/recordings/{id}/cancel` → 200 `RecordingView` (`CANCELLED`), только до `READY`.

## 4. Расшифровка

`GET /api/v1/meetings/recordings/{id}/transcript?cursor=0&limit=500` → 200 `TranscriptView`; `409`, если расшифровки еще нет.

```json
{
  "recording_id": "8a0e1f4e-0c5c-4cc2-9a3e-2f3b7d0c1a11",
  "language": "ru",
  "duration_ms": 3720400,
  "diarized": true,
  "speakers": [
    {"label": "S1", "display_name": "Анна", "speaking_seconds": 1520.0},
    {"label": "S2", "display_name": null, "speaking_seconds": 980.5}
  ],
  "segments": [
    {"index": 0, "start_ms": 0, "end_ms": 6500, "speaker": "S1", "text": "Коллеги, начинаем."}
  ],
  "next_cursor": 500
}
```

`PATCH /api/v1/meetings/recordings/{id}/speakers` — тело `SpeakerRename`, например `{"names": {"S1": "Анна", "S2": null}}`, → 200 `TranscriptView` (первая страница). Только метки этой записи; голосовые профили не создаются.

## 5. Протокол встречи

- `GET /api/v1/meetings/recordings/{id}/minutes` → 200 `MinutesView`; `409`, пока статус не `READY`.

```json
{
  "recording_id": "8a0e1f4e-0c5c-4cc2-9a3e-2f3b7d0c1a11",
  "summary": "Обсудили запуск продукта и бюджет рекламы.",
  "decisions": [
    {"text": "Запуск переносится на 15 декабря.", "source_segments": [3]}
  ],
  "action_items": [
    {
      "text": "Подготовить обновленный медиаплан",
      "assignee": "Мария",
      "due_date": "2026-12-12",
      "due_text": "до 12.12",
      "source_segments": [4]
    }
  ],
  "open_questions": ["Нужен ли пресс-релиз до запуска?"],
  "generated_by": "gigachat:GigaChat-2-Pro",
  "generated_at": "2026-12-10T12:20:00Z",
  "meeting_date": "2026-12-10"
}
```

- `POST /api/v1/meetings/recordings/{id}/minutes:regenerate` → 202 `RecordingView` (`ANALYZING`). Расходует AI-бюджет; при исчерпании → `429`.

Поля:
- `assignee` и `due_date` — только если явно прозвучали, иначе `null`;
- `source_segments` — индексы сегментов расшифровки.

## 6. Удаление

- `DELETE /api/v1/meetings/recordings/{id}` → 204: аудио, расшифровка, спикеры, протокол, задачи, согласие; запись у облачного провайдера удаляется, если API это позволяет.
- `DELETE /api/v1/meetings/recordings/{id}/audio` → 200 `RecordingView` с `audio_retained_until = null`: удаляется только аудио.

## 7. Внутренний API удаленного worker (RC8.5)

Только сервисный токен worker, не браузер:
- `POST /internal/transcription/claim` → задача и одноразовая ссылка (TTL 15 мин) на нормализованный файл;
- `PUT /internal/transcription/{job_id}/result` → `Transcript`;
- `POST /internal/transcription/{job_id}/fail` → код ошибки.

Детали — в ADR RC8.5.

## 8. Не входит в контракт

- потоковая/живая расшифровка;
- загрузка видео;
- голосовая идентификация участников;
- поиск по расшифровкам (RC6);
- отправка расшифровки в Telegram: RC5 получает только событие «Протокол готов».
