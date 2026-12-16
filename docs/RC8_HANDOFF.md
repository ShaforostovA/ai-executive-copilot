# RC8 — AI-стенографист: handoff (этап RC8.1, ядро)

Дата: 11.12.2026. Исполнитель: Claude Code. Ветка: `feat/claude/rc8-transcription-core` поверх `feat/claude/rc8-transcription-design` (Draft MR !43). Merge в `main` запрещен до восстановления CI и объединения RC4/RC5.

Архитектура — `docs/architecture/MEETING_TRANSCRIPTION.md`; API-контракт (проект) — `docs/MEETING_TRANSCRIPTION_API_CONTRACT.md`; выбор провайдера — `docs/architecture/MEETING_TRANSCRIPTION_EVALUATION.md`.

## 1. Что реализовано

Все компоненты — в `backend/src/copilot_api/transcription/`. Они не подключены к FastAPI, моделям БД, миграциям и Compose.

| Компонент | Файл | Суть |
|---|---|---|
| Граница провайдера, ошибки, отмена | `provider.py` | `TranscriptionProvider.transcribe(request, cancel=, progress=)`; `CancellationToken` (потокобезопасный, работает и из потока faster-whisper); ошибки с кодами: `engine_unavailable` (повтор), `unsupported_format` / `too_long` / `no_audio` (без повтора), `cancelled` |
| Mock-провайдер | `mock.py` | детерминированная синтетическая DEMO-встреча, обрезается по длительности фрагмента; аудио не декодируется |
| Локальный faster-whisper | `whisper.py` | optional dependency (`backend/requirements-transcription.txt`, не в `requirements.lock`); ленивый импорт и загрузка модели при первой задаче в worker; `local_files_only=True` — веса не скачиваются без явного разрешения; отказ, если план ресурсов не позволяет; отмена между сегментами |
| CPU/GPU/RAM | `hardware.py` | учет лимитов контейнера (cgroup v2/v1), CUDA через ctranslate2 без torch; `plan_local_engine` отказывает вместо OOM (резерв 1 ГБ под PostgreSQL/API) |
| Валидация файлов, лимиты | `audio.py`, `pipeline.py` | формат по содержимому (WAV/MP3/M4A/OGG/FLAC/WebM), размер, расширение = содержимое; длительность — после ffprobe (`too_long`, `no_audio`) |
| Нормализация | `media.py` | ffprobe/ffmpeg без shell, `-protocol_whitelist file`, 1 поток, таймаут; отмена убивает процесс; первая аудиодорожка → 16 кГц mono FLAC; нарезка фрагментов |
| Разбиение и сборка | `chunking.py` | фрагменты по 10 мин с перекрытием 2 с; при сборке сегмент принадлежит фрагменту, чей интервал содержит его середину (дубли перекрытия удаляются); метки спикеров разных фрагментов не смешиваются |
| Разделение по участникам | `diarization.py` | интерфейс `SpeakerDiarizer`, `MockDiarizer`; `assign_speakers` — по максимальному перекрытию, анонимные `S1`, `S2`…; сегмент без достаточного перекрытия остается без спикера (не угадываем); голосовые векторы не хранятся |
| Конвейер | `pipeline.py` | probe → проверка → нормализация → фрагменты → сборка → диаризация → протокол; прогресс по этапам; временные файлы удаляются всегда; сбой диаризации/протокола не губит расшифровку (предупреждение) |
| Worker | `worker.py` | `JobSource` (in-memory сейчас; PostgreSQL — RC8.2; HTTP для внешнего узла — RC8.5); наблюдатель отмены и таймаута; один тяжелый job за раз; по SIGTERM текущая задача отменяется и возвращается как `RETRY` |
| CLI | `__main__.py` | `python -m copilot_api.transcription hardware` / `transcribe FILE --provider mock\|faster_whisper` — smoke-тест образа worker или внешнего узла |
| Протокол встречи | `minutes.py` | модели `MeetingMinutes`/`Decision`/`ActionItem`; mock-анализ: «Решение/Договорились/Утвердили», «Поручение:», обращение по имени + повелительный глагол, «Нужно…», сроки «до 12.12», «до пятницы», «завтра»; `ground_minutes` — проверка любого результата (в т. ч. будущего GigaChat) по расшифровке |
| Настройки | `settings.py` | префикс `COPILOT_TRANSCRIPTION_*`, по умолчанию `provider=disabled`; в production запрещены mock и загрузка моделей |
| Frontend-прототип | `frontend/src/meetings/` | форма загрузки с обязательным согласием участников и текстом о передаче/хранении, просмотр протокола с переходом к фрагменту, прогресс/ошибки; только DEMO-данные, не подключен к `App.tsx` и API |

### Правило «не выдумывать»

- **Ответственный.** Назначается только при прямом обращении по имени в той же фразе («Мария, подготовь…»). Слова-обращения («Коллеги», «Хорошо», «Итак») именем не считаются.
- **Проверка по расшифровке.** `ground_minutes` удаляет:
  - ответственного, чье имя не звучит в процитированных фрагментах (с учетом падежей: «Марии» → «Мария»);
  - срок, формулировки которого нет в источнике;
  - пункты без источников и ссылки на несуществующие фрагменты.
- **Неясные сроки.** «Как можно скорее» не считается сроком. Относительный срок без даты встречи сохраняется как текст, без даты.
- **UI.** Показывает «не назван» и «дата не определена» вместо пустых полей.

### Тяжелые модели и основной процесс

- `copilot_api.main` не импортирует модули транскрипции. Импорт `whisper.py` и CLI не тянет `faster_whisper`, `ctranslate2` и `torch` — это проверяет тест в подпроцессе.
- Модель загружается только внутри worker, при первой задаче с `provider=faster_whisper`, и только если `plan_local_engine` разрешает.

## 2. Тесты

- **Всего по RC8 — 62 теста.**
  - `test_rc8_provider_contract.py` — 16 contract-тестов.
    - Mock и faster-whisper adapter (через fake-модуль с тем же API) проверяются одинаково: упорядоченные сегменты внутри длительности, прогресс, ранняя и промежуточная отмена, неподдерживаемый язык, объявленные возможности, коды ошибок.
    - Отдельно для adapter: ленивость, запрет скачивания, отказ на VPS-профиле, ошибка загрузки весов, одна загрузка при конкуренции потоков, отсутствие тяжелых импортов в приложении.
  - `test_rc8_pipeline.py` — 18 тестов.
    - Нарезка, сборка, диаризация, детекция cgroup, планы моделей, mock-анализ и `ground_minutes`.
    - Реальный ffmpeg на синтетическом аудио: probe, нормализация, нарезка, битый файл, отмена и таймаут процесса.
    - Конвейер целиком, лимиты, деградация шагов, очистка временных файлов.
    - Worker: готово / отмена / ошибка / таймаут / повтор / остановка.
  - Плюс 28 тестов RC8.0.
- **Синтетическое аудио.** Тоны генерируются тестами или `ffmpeg -f lavfi`; реальные записи не используются.
- **Без ffmpeg** (CI-образ без него) 7 тестов пропускаются, остальные проходят.
- **Backend целиком:** 167 passed (139 unit + 28 PostgreSQL). Ruff check/format, compileall, `pip check` — PASS. Alembic: 1 head `20261126_0002`, новых миграций нет.
- **Frontend:** lint, typecheck, build — PASS; Vitest 86 passed, из них 8 — прототип RC8.
- **CI — CI BLOCKED** до self-hosted runner (#7).

## 3. Ресурсы

Замер конвейера без модели в контейнере разработки, 2 vCPU:
- синтетический час M4A (AAC 64 кбит/с, 29,6 МБ) → 6 фрагментов;
- итог: 26 с, ~1 ядро, ~60 МБ RSS.
- Нормализация в FLAC заняла 12,6 с.

На VPS ожидается в 1,5–2 раза медленнее, это стоит подтвердить на staging.

| Режим | Где | Требования |
|---|---|---|
| Оркестрация (mock / облачный STT) | VPS | ~0,5–1 ядро на время ffmpeg, < 300 МБ RAM, диск ~1,2× файла + FLAC ~50–60 МБ/ч речи, один фрагмент на диске |
| faster-whisper tiny/base (только проверка) | VPS допускается планом при ≥ 1,6–1,8 ГБ свободной RAM | качество для русского низкое |
| faster-whisper small | VPS — отказ (нужно ~1,6 ГБ + 1 ГБ резерва при ~2 ГБ свободных) | ≥ 2 CPU, ~2,6 ГБ свободной RAM |
| medium / large-v3-turbo / large-v3 | только внешний узел | ≥ 4–8 CPU и 4–6 ГБ RAM или GPU с ≥ 2–4 ГБ VRAM |

Цифры памяти моделей — оценка до замера на тестовом хосте (`MODEL_REQUIREMENTS` в `hardware.py`). Узел проверяется командой `python -m copilot_api.transcription hardware`.

## 4. Что согласовать с Kimi (Issue)

1. **Миграции RC8.2** (таблицы записей, задач, сегментов, протоколов, согласий) — только после объединения heads RC4/RC5, от единственного head.
2. **Сервис `transcription-worker`.**
   - Отдельный образ с ffmpeg; `requirements-transcription.txt` — только для образа с локальной моделью.
   - Отдельный compose-профиль с `cpus`/`mem_limit`.
   - Глобальные Compose-конфигурации сейчас не меняются.
3. **Точка интеграции с RC6** (семантическая память): событие «расшифровка готова» / «запись удалена».
4. **CI:** нужен ли ffmpeg в образе `backend:test`. Без него 17 тестов RC8 явно пропускаются (skipped, не PASS).

## 5. Следующий этап (RC8.2)

После merge RC4 + RC5 и восстановления CI:
- миграция RC8 и PostgreSQL `JobSource` (`FOR UPDATE SKIP LOCKED`, lease, attempts);
- upload API со стримингом и лимитами, consent, DELETE, capabilities — по контракту;
- подключение прототипа страницы «Встречи».

Затем:
- **RC8.3** — сервис worker и облачный STT за флагом, замер провайдеров по протоколу оценки;
- **RC8.4** — GigaChat-extractor с `ground_minutes`;
- **RC8.5** — внешний вычислительный узел.

## 6. Публикация, review и подготовка RC8.2 (14.12.2026)

Публикация RC8.1 (выполнена владельцем 13.12 через `publish-rc8.ps1`), проверено в GitLab 14.12:
- ветка `feat/claude/rc8-transcription-core` @ `66e7f1dd88e4911d0a95d23a3f1b6cb94bda6dfc`;
- **Draft MR !44** → `feat/claude/rc8-transcription-design` (не `main`), labels `ci-blocked`, `claude-handoff`, `rc8`;
- **Issue #13** «RC8: согласование миграций, сервиса transcription-worker и событий для RC6» — открыт;
- pipelines MR — failed без jobs (как у всех веток, Issue #7).

Ответ Kimi в #13 / !45 (прочитан из зеркала):
- `docs/architecture/RC6_RC8_INDEXING_CONTRACT.md`, `docs/RC8_SEMANTIC_HANDOFF.md`;
- head после интеграции RC4+RC5 — `20261210_0004`;
- порядок `20261210_0004 → rc8_20261214_0001 → rc6_20261214_0001`.

Новые коммиты в этой ветке:
- `docs/RC8_REVIEW.md` — самостоятельный review RC8.1: находки F1–F14, исправления, 43 regression-теста (`tests/test_rc8_review.py`), остаточные риски;
- `docs/architecture/RC8_2_IMPLEMENTATION_PLAN.md` — план RC8.2: модели, `PostgresJobSource`, загрузка, изоляция, согласие, отмена/удаление, retention, API, frontend; соответствие требованиям Kimi;
- `docs/architecture/MEETING_TRANSCRIPTION_BENCHMARK.md` + `transcription/benchmark.py` + `scripts/benchmark_transcription.py` — бенчмарк faster-whisper CPU/CUDA на синтетической речи espeak-ng без скачивания моделей (7 тестов);
- контракт API: новые коды ошибок и предупреждений, пометка о двухшаговой загрузке.

Миграции RC8.2 не созданы — ждут подтверждения head от Kimi в #13.

Тесты (локально):
- backend с PostgreSQL 16 — 216 passed, 1 skipped;
- RC8 — 112 тестов; без ffmpeg — 95 passed, 17 skipped;
- с реальным faster-whisper 1.2.1 — 111 passed, 1 skipped;
- ruff/format/compileall/pip check — OK;
- frontend Vitest — 86 passed (без изменений).

Блокеры:
1. CI без jobs (#7) — результаты только локальные.
2. Merge RC4/RC5 в `main` и подтверждение head `20261210_0004` в #13 — до этого нет миграции RC8.2.
3. Решения Kimi по вопросам `RC8_2_IMPLEMENTATION_PLAN.md` §14: загрузка, Compose-сервис, ffmpeg в CI, маршрут `/meetings`, UUID сегментов.
4. Реальный замер faster-whisper требует весов на диске и оборудования владельца (CPU и GPU). Скачивание моделей и запуск на GPU в среде Claude не выполнялись.
5. Docker-образ worker'а не собирался: в среде Claude нет Docker.

## 7. RC8.2 — persistence, очередь, worker, API, frontend (14.12.2026)

Ветка `feat/claude/rc8-persistence` от `integration/kimi/rc4-rc5@9678fe2`. Решения Kimi — Issue #13. Ядро RC8.1 влито merge-коммитом. Draft MR → `integration/kimi/rc4-rc5`.

- **Миграция:** `rc8_20261214_0001` (`down_revision = 20261210_0004`) — итоговый единственный head. Контракт для RC6/RC7 — `docs/RC8_PERSISTENCE_CONTRACT.md`.
- **Схема:** 9 таблиц. Составные FK `(recording_id, organization_id, owner_id)` на всех дочерних таблицах. Цитаты протокола — только на сегменты своей встречи, с каскадом при повторной транскрипции.
- **Очередь:** `PostgresJobSource` — SKIP LOCKED, lease token + generation (fencing) с проверкой `lease_until > now()` по часам БД, heartbeat, backoff с jitter, восстановление и `worker_crashed` после исчерпания попыток, проверка согласия (`consent_mismatch`).
- **Worker:** `python -m copilot_api.transcription worker`. Каждая задача — дочерний процесс в своей сессии; его группа убивается при отмене, потере lease, таймауте и удалении записи. Обслуживание retention: `maintenance`. Мы не обещаем прервать faster-whisper изнутри: обработку останавливает kill процесса.
- **Хранилище:** потоковая загрузка с подсчетом фактических байтов, проверка сигнатуры, атомарный rename, уборка осиротевших файлов. Политики аудио выбираются до согласия: удалить сразу, хранить N ч для прослушивания или свой срок; для `FAILED` — 72 ч на ручной retry.
- **API:** `/api/v1/meetings` — `docs/MEETING_TRANSCRIPTION_API_CONTRACT.md`. Есть Range-аудио, правка расшифровки с сохранением ID, имена спикеров, проверка протокола (ИИ / вручную, предложено / подтверждено / отклонено), экспорт MD/TXT, cancel/retry/retranscribe/delete.
- **Frontend:** `/meetings` (маршрут — отдельный коммит). Плеер с переходом по таймкодам, редактирование, адаптивная верстка. Mock STT всегда помечен.
- **GigaChat-протокол:** `transcription/gigachat_minutes.py` — через существующий `GigaChatProvider` и общий бюджет `ai_requests`, map-reduce по фрагментам. Подключен к worker через `COPILOT_TRANSCRIPTION_MINUTES_EXTRACTOR=gigachat`, owner IDs приходят из queued recording, provider/engine закрываются на shutdown. AI/validation failures оставляют transcript с явными warnings. Тесты только с MockTransport/PostgreSQL; реальный GigaChat не вызывался. `minutes_extractor=mock` запрещен в production, а UI показывает повторное извлечение только для поддерживаемого mock режима.
- **Compose:** optional `infra/compose.transcription.yml` и `backend/Dockerfile.transcription-worker` (ffmpeg 7.1.6, trixie). Не собирались: в среде Claude нет Docker.
- **Демо и проверки:** `docs/RC8_LOCAL_DEMO.md` — `scripts/rc8_vertical_slice.py` и `e2e/meetings-live.spec.ts`. Оба прошли на живом стенде (desktop + mobile).
