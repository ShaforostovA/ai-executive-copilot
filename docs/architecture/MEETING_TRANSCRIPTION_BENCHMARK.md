# RC8 — локальный бенчмарк faster-whisper (CPU и CUDA)

Дата: 14.12.2026. Код: `backend/src/copilot_api/transcription/benchmark.py`, CLI `backend/scripts/benchmark_transcription.py`, тесты `backend/tests/test_rc8_benchmark.py`.

Цель — воспроизводимо измерить на конкретной машине:
- время загрузки модели;
- скорость (RTF);
- пиковую RAM и VRAM;
- точность (WER/CER) на заранее известном тексте.

По этим данным выбирается модель для worker'а: VPS или отдельный узел (RC8.5).

## 1. Ограничения

- **Модели не скачиваются.** Провайдер работает с `allow_download=False`, то есть `local_files_only=True`. Флага, который это меняет, в бенчмарке нет. Если весов нет на диске, случай помечается `unavailable` (`LocalEntryNotFoundError`), сетевых обращений нет. Проверено 14.12 с реальным faster-whisper 1.2.1 / CTranslate2 4.9.3.
- **Только синтетическое или явно разрешенное аудио.** По умолчанию речь синтезирует espeak-ng (голос `ru`) из придуманного сценария планерки (`SYNTHETIC_SCRIPT`). Имена, суммы и даты в нем вымышлены. Свой файл принимается только с `--audio-permitted`: оператор подтверждает, что это синтетика или запись с разрешенным использованием, а не рабочее совещание.
- **В отчете нет текста расшифровки.** Только метрики. `--keep-text` добавляет гипотезы для ручного просмотра синтетики.
- **Без платных API.** Только локальный движок.

## 2. Подготовка (один раз, вручную)

```bash
cd backend
python -m venv .venv-bench && . .venv-bench/bin/activate
pip install -e . -r requirements-transcription.txt     # faster-whisper>=1.1,<2
sudo apt install ffmpeg espeak-ng                      # или пакеты ОС
```

Веса скачивает оператор отдельной явной командой. Это его действие, бенчмарк этого не делает:

```bash
# вариант A: обычный каталог CTranslate2
huggingface-cli download Systran/faster-whisper-small --local-dir /models/faster-whisper-small
# вариант B: кэш Hugging Face (каталог models--Systran--faster-whisper-small внутри)
HF_HOME=/models/hf huggingface-cli download Systran/faster-whisper-small
```

CUDA:
- нужны драйвер NVIDIA и библиотеки cuBLAS/cuDNN, совместимые с установленным CTranslate2 (см. README faster-whisper);
- `ctranslate2.get_cuda_device_count()` должен вернуть ≥ 1;
- пиковая VRAM читается через `nvidia-smi`, если он есть.

## 3. Запуск

```bash
# CPU, модель small из каталога CTranslate2, 3 повтора сценария (~2 мин речи), 3 замера
python scripts/benchmark_transcription.py --model small \
  --model-path small=/models/faster-whisper-small \
  --device cpu --synthetic-repeats 3 --repeats 3 --output bench-cpu-small.json

# CUDA, несколько моделей из кэша HF
python scripts/benchmark_transcription.py --model small --model large-v3-turbo \
  --model-dir /models/hf/hub --device cuda --repeats 3 --output bench-cuda.json

# CPU и CUDA в одном отчете; модель больше рекомендуемой для числа ядер
python scripts/benchmark_transcription.py --model medium --model-dir /models/hf/hub \
  --device cpu --device cuda --allow-slow-cpu --output bench-medium.json

# явно разрешенный тестовый файл с эталонным текстом
python scripts/benchmark_transcription.py --model small --model-path small=/models/faster-whisper-small \
  --audio permitted-test.wav --reference permitted-test.txt --audio-permitted
```

Код выхода:
- `0` — все случаи `ok` или `refused` (планировщик ресурсов отказал заранее);
- `1` — есть `unavailable` (нет движка или весов) или `failed`.

## 4. Что измеряется

Для каждой пары модель × устройство:

| Поле | Смысл |
|---|---|
| `status` | `ok`, `refused` (`plan_local_engine`: мало RAM/ядер, нет GPU), `unavailable` (нет пакета/весов), `failed` (ошибка конвейера, код) |
| `device`, `compute_type`, `cpu_threads` | план `hardware.plan_local_engine`: CPU int8, CUDA int8_float16 |
| `load_seconds`, `load_peak_rss_mb` | загрузка модели отдельно от распознавания |
| `runs[].wall_seconds`, `rtf` | полный конвейер worker'а: ffprobe → FLAC 16 кГц → фрагменты по 10 мин → распознавание. RTF = время / длительность аудио |
| `runs[].timings_ms` | разбивка по этапам `probe`, `normalize`, `transcribe` |
| `runs[].cpu_seconds` | CPU процесса и дочерних ffmpeg (на Windows — только процесс) |
| `runs[].peak_rss_mb`, `peak_gpu_mb` | пик RSS процесса (опрос 10 Гц), пик занятой VRAM всех GPU (`nvidia-smi`, 2 Гц) |
| `runs[].wer`, `cer` | против эталона (`evaluation.py`: регистр, «ё», пунктуация не считаются ошибками). CER не считается для эталона длиннее 6000 символов: O(n²) на чистом Python |
| `runs[].warnings` | например `asr_hallucinations_filtered` |
| `summary` | медианы по повторам |

`environment` фиксирует воспроизводимость:
- профиль железа (cgroup-aware) и модель CPU;
- ОС, Python;
- версии faster-whisper, CTranslate2, ffmpeg, espeak-ng;
- `OMP_NUM_THREADS`.

`audio.sha256` — хэш входного файла. Синтетика детерминирована: espeak-ng 1.51 дает `d66c6dd2…f33f2b4e` для 1 повтора (37,7 с) и `56ec8ffd…262dfbfa2` для 3 повторов. Другой хэш означает другую версию espeak-ng, и результаты не сравнимы напрямую.

## 5. Как читать

- Синтетическая речь espeak-ng разборчива, но не похожа на живую: нет шумов, перебиваний, акцентов. CER на ней — нижняя граница ошибок, проверка «движок работает», а не оценка качества на встречах. Качество на живой речи оценивается по `MEETING_TRANSCRIPTION_EVALUATION.md` на согласованном корпусе.
- Первый замер включает прогрев (кэши ОС, JIT CUDA). Решения принимаются по медиане `summary`.
- Для VPS (2 vCPU, 4 ГБ) ориентир такой: модель допустима, если `refused` нет, `max_peak_rss_mb + 1024 МБ резерва` ≤ доступной RAM и `median_rtf` ≤ 1,0. Иначе нужна облачная обработка или отдельный узел.

## 6. Проверено в этой ветке

| Проверка | Результат |
|---|---|
| Тесты harness с фальшивым движком (`test_rc8_benchmark.py`) | WER/CER = 0 на эхо-движке, отказ CUDA без GPU, отказ по RAM, `local_files_only=True` во всех вызовах, нет текста в отчете, временные каталоги удалены |
| Реальный faster-whisper 1.2.1 без весов | `small/cpu` → `unavailable (LocalEntryNotFoundError)` за ~1 с, кэш HF не создан; `small/cuda` → `refused` (нет GPU) |
| Совместимость API | параметры `WhisperModel(...)`/`transcribe(...)` и поля `Segment` (`avg_logprob`, `no_speech_prob`) существуют в 1.2.1 — тест `test_real_faster_whisper_api_surface_and_offline_refusal` |

Исторически распознавание с весами не выполнялось в cloud окружении Claude. Ниже — отдельная локальная проверка на новом ПК.

## 7. Реальный faster-whisper-small — 16.12.2026

Открытая модель `Systran/faster-whisper-small` (MIT), revision `536b0662742c02347bc0e980a01041f333bce120`, 483 546 902 bytes, загружена явно в отдельный optional environment. Synthetic Russian TTS создан через disposable Docker + espeak-ng; длительность 16.285 s, только вымышленный текст. Основной backend image не содержит модели/optional dependencies.

Сначала выявлена несовместимость `faster-whisper 1.2.1` с `av 19.1.0` (`av.open(metadata_errors=...)` → TypeError). `requirements-transcription.txt` теперь ограничивает `av>=16,<19`; с `av 18.1.1` прямой engine call и полный worker pipeline прошли. Optional compatibility tests: **5 passed, 2 expected skips**; `pip check` PASS.

Два полных прогона на CPU, Windows 11, 16 logical CPU:

| Метрика | Результат |
|---|---:|
| Status | **ok** |
| Model load | 0.993 s |
| Median wall time | 2.288 s |
| Median RTF | **0.1406** |
| Peak RSS после загрузки | **545.3 MiB** |
| Segments | 7 |
| Median WER | **0.68** |
| Median CER | **0.2216** |
| Warnings | `diarization_unavailable` |

Это доказывает работоспособность локального adapter/ffmpeg/pipeline, но не хорошее качество на живой русской речи. Роботизированный TTS имеет высокий WER; нужна отдельная оценка на согласованном корпусе. Результат нельзя переносить на VPS 2 vCPU/3.8 GiB по latency, несмотря на умеренный RSS. CUDA не проверялась.
