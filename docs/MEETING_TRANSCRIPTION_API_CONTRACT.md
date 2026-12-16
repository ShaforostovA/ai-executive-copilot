# RC8 — API-контракт AI-стенографиста

Статус: **реализовано в RC8.2** (ветка `feat/claude/rc8-persistence`).
- Router: `backend/src/copilot_api/transcription/router.py`.
- Схемы: `transcription/api_schemas.py`.
- Тесты: `tests/integration/test_rc8_api_postgres.py`.

Общий `docs/API_CONTRACT.md` дополняется после согласования с Kimi. Черновик RC8.0 (multipart-загрузка) заменен решением из Issue #13.

Общие правила — как у существующего API:
- префикс `/api/v1/meetings`;
- серверная сессия (cookie) и проверка Origin/CSRF для изменяющих запросов;
- владелец берется только из сессии;
- ошибки в общем формате `{"error": {"code", "message", "request_id"}}`.

Чужой или несуществующий `recording_id` → `404 not_found` (IDOR не различает).

Если `COPILOT_TRANSCRIPTION_PROVIDER=disabled`:
- `capabilities` возвращает `enabled: false`;
- изменяющие endpoints → `503 transcription_disabled`.

## 1. Возможности

`GET /capabilities` → `CapabilitiesView`:
- `enabled`, `provider`;
- `mock_transcription` — результаты синтетические, их нельзя выдавать за распознанную речь;
- `formats`, `max_upload_mb`, `max_duration_minutes`, `diarization`;
- `audio_leaves_infrastructure`, `processor`;
- `consent_text_version`;
- `retention_options` — `delete_after_processing` (0 ч), `keep_for_playback` (N ч), `custom` (1…`max_retention_hours`);
- `default_retention_policy`, `failed_audio_retention_hours`;
- `owner_quota_mb`, `used_storage_mb`.

Срок хранения и обработчик показываются **до** подтверждения согласия.

## 2. Загрузка (два шага)

1. `POST /recordings` (JSON `RecordingCreate`):
   - поля: `title`, `file_name`, `size_bytes`, `meeting_at` (с offset), `meeting_timezone` (IANA, необязательно), `language`, `diarize`, `expected_speakers`, `consent_confirmed: true`, `consent_text_version`, `retention_policy`, `retention_hours` (для `custom`);
   - атомарно резервируются слот активной загрузки, объем квоты и лимит созданий в час;
   - сохраняется согласие (версия текста, провайдер, срок хранения);
   - ответ `201 {recording, upload_url}`.
2. `PUT /recordings/{id}/content`:
   - `Content-Type: application/octet-stream`, обязательный `Content-Length`, равный `size_bytes`;
   - тело пишется потоком; считаются фактически полученные байты, лимит действует независимо от заголовков и proxy;
   - сигнатура формата проверяется по первым 64 байтам;
   - один PUT на запись одновременно (fencing-токен);
   - успех → `202 RecordingView` (`UPLOADED`) и ровно одна задача в очереди.

Ошибки:

| Код | Когда |
|---|---|
| `422 consent_version_unknown` | версия текста согласия устарела |
| `413 file_too_large` | размер больше лимита |
| `415 unsupported_media_type` | не `application/octet-stream` |
| `411 length_required` | нет `Content-Length` |
| `422 size_mismatch` | `Content-Length` ≠ `size_bytes` |
| `422 unsupported_format`, `format_mismatch`, `empty_file` | файл не прошел проверку |
| `400 upload_incomplete` | обрыв загрузки |
| `409 upload_in_progress`, `already_uploaded`, `upload_aborted` | конфликт загрузки |
| `409 active_limit` | слишком много активных загрузок |
| `507 quota_exceeded` | квота хранения исчерпана |
| `507 insufficient_storage` | на томе нет места |
| `429 rate_limit_exceeded` | слишком много созданий за час |

Proxy: route-scoped `client_max_body_size 210m` только для `…/content` (предложение Kimi, не production-изменение).

## 3. Список, статус, жизненный цикл

- `GET /recordings?limit=20&cursor=…` → `{items: RecordingView[], next_cursor}`, keyset по `(created_at, id)`.
- `GET /action-items?limit=12` → до 50 настоящих `proposed`/`confirmed` поручений владельца из `minutes_items`; rejected не возвращаются. Каждый элемент содержит item/recording IDs, название встречи, текст, ответственного, срок, origin/review status, mock marker и updated_at. Сортировка: сначала ближайшие явные `due_date`, затем без даты по обновлению. Не создает `AnalysisResult` и не вызывает AI.
- `GET /recordings/{id}` → `RecordingView`:
  - статус: `status` (`UPLOADING`, `UPLOADED`, `PROCESSING`, `ANALYZING`, `READY`, `FAILED`, `CANCELLED`), `stage`, `progress_percent`, `error`;
  - источник расшифровки: `transcript_provider`, `transcript_model`, `mock_transcript`, `transcript_revision`, `warnings`;
  - аудио: `audio_available`, `audio_retained_until`, `retention_policy`, `retention_hours`;
  - доступные действия: `can_cancel`, `can_retry`, `can_retranscribe`.
- `POST /recordings/{id}/cancel`:
  - до обработки — сразу `CANCELLED`;
  - во время обработки — флаг для worker'а (≤ heartbeat 15 с, процесс задачи убивается);
  - финальный статус → `409 already_finished`.
- `POST /recordings/{id}/retry` — ручной повтор из `FAILED`/`CANCELLED`, пока аудио хранится.
- `POST /recordings/{id}/retranscribe` — полная повторная транскрипция `READY`-записи. Сегменты получают новые UUID; подтвержденные и пользовательские пункты протокола сохраняются с `needs_review`.
- `DELETE /recordings/{id}` → `204`. Жесткое удаление строк и файла без задержки; обработка прерывается.
- `DELETE /recordings/{id}/audio` → `RecordingView`. Удаляется только аудио; во время обработки → `409`.

Коды `error`:
- `unsupported_format`, `too_long`, `no_audio`, `media_timeout`, `timeout` — постоянные;
- `engine_unavailable`, `insufficient_storage` — повторяются автоматически;
- `worker_crashed` — исчерпаны попытки после падений;
- `consent_mismatch` — сменился обработчик, на который давалось согласие;
- `audio_missing`, `unknown`.

## 4. Аудио

`GET /recordings/{id}/audio`:
- только владелец;
- поддерживает `Range` (`206` + `Content-Range`);
- `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`;
- без файла → `404 audio_not_available`.

## 5. Расшифровка

- `GET /recordings/{id}/transcript?cursor=-1&limit=200` → `TranscriptView`:
  - `revision`, `provider`, `model`, `mock_transcript`;
  - `speakers[] {label, display_name, speaking_seconds}`;
  - `segments[] {segment_id, index, start_ms, end_ms, speaker, text, edited, original_text, confidence}`;
  - `next_cursor` — индекс последнего сегмента страницы.
  - До первой готовой расшифровки → `409 not_ready`.
- `PUT /recordings/{id}/segments/{segment_id}` `{text}` — правка; `segment_id` сохраняется, исходный текст движка — в `original_text`.
- `PUT /recordings/{id}/speakers` `{names: {"S1": "Анна", "S2": null}}` — имена меток этой записи.

## 6. Протокол

`GET /recordings/{id}/minutes` → `MinutesView`:
- `schema_version: 1`, `summary`, `summary_origin` (`ai`/`user`), `open_questions`, `generated_by`, `generated_at`;
- `transcript_revision`, `stale`, `warnings`;
- `decisions[]` и `action_items[]` — `ItemView`:
  - `item_id`, `kind`, `text`, `assignee`, `due_date`, `due_text`;
  - `origin`, `review_status`, `edited`, `needs_review`;
  - `sources[] {segment_id, index, start_ms}` — для перехода к таймкоду.

Изменения (каждое возвращает обновленный `MinutesView`):
- `PUT …/minutes/summary` `{summary}` → `summary_origin = user`;
- `POST …/minutes/items` (`201`) `{kind, text, assignee?, due_date?, due_text?, source_segment_ids[]}`:
  - `origin = user`, `review_status = confirmed`;
  - сегмент другой встречи → `422 invalid_source`;
- `PUT …/minutes/items/{item_id}` — частичная правка, `edited = true`, `item_id` сохраняется;
- `POST …/minutes/items/{item_id}/confirm` | `reject` | `reopen`;
- `DELETE …/minutes/items/{item_id}`;
- `POST …/minutes/regenerate`:
  - только mock-экстрактор (детерминированные правила); `CapabilitiesView.minutes_extractor` позволяет UI скрыть кнопку для `none`/`gigachat`;
  - пользовательские, правленые, подтвержденные и отклоненные пункты не трогаются;
  - GigaChat здесь не вызывается.

## 7. Production AI-протокол

`COPILOT_TRANSCRIPTION_MINUTES_EXTRACTOR=gigachat` включает существующий `GigaChatMinutesExtractor` в transcription worker. Требуются `COPILOT_GIGACHAT_ENABLED=true` и credentials. Каждый chunk предварительно использует общий owner-scoped `ai_requests` budget; `minutes_max_chunk_chars=24000`, `minutes_max_chunks=8` ограничивают контекст и число completions. Segment IDs остаются глобальными и проходят `ground_minutes`. Budget/provider/validation failures не удаляют готовую транскрипцию, а добавляют warnings `minutes_ai_limit`, `minutes_failed` или `minutes_invalid`. MockTransport и PostgreSQL tests не являются live GigaChat acceptance.

## 8. Экспорт

`GET /recordings/{id}/export?format=md|txt` → `attachment`:
- заголовок и дата встречи с зоной;
- пометка mock-расшифровки;
- summary, решения и поручения со статусом («предложено ИИ» / «подтверждено» / «добавлено вручную») и таймкодами источников;
- открытые вопросы, расшифровка с таймкодами и именами спикеров;
- отклоненные пункты не экспортируются.

## 9. Внутренний API удаленного worker (RC8.5)

Только сервисный токен worker, не браузер:
- `POST /internal/transcription/claim` → задача и одноразовая ссылка (TTL 15 мин) на нормализованный файл;
- `PUT /internal/transcription/{job_id}/result` → `Transcript`;
- `POST /internal/transcription/{job_id}/fail` → код ошибки.

Детали — в ADR RC8.5.

## 10. Не входит в контракт

- потоковая/живая расшифровка;
- загрузка видео;
- голосовая идентификация участников;
- поиск по расшифровкам (RC6);
- отправка расшифровки в Telegram: RC5 получает только событие «Протокол готов» (RC8.4).
