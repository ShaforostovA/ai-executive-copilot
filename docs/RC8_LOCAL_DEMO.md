# RC8.2 — локальный mock vertical slice стенографиста

Сценарий: synthetic WAV → загрузка → очередь PostgreSQL → worker → расшифровка (**mock STT**) → протокол (mock-правила) → frontend → прослушивание фрагмента → удаление.

Реальные записи, модели и платные API не используются. Mock-расшифровка — синтетический текст, он не распознан из файла. UI и экспорт всегда помечают его как `MOCK STT`.

## 1. Что нужно

- то, что уже нужно для `docs/LOCAL_DEMO.md`: Docker с PostgreSQL 17 из `infra/compose.dev.yml`, Python venv backend, Node frontend;
- **ffmpeg/ffprobe** в `PATH`. Windows: `winget install Gyan.FFmpeg`, затем новое окно PowerShell; проверка `ffmpeg -version`.

## 2. Windows (PowerShell)

Окно 1 — demo с включенным стенографистом. Переменные наследуются процессом backend:

```powershell
$env:COPILOT_TRANSCRIPTION_PROVIDER = "mock"
$env:COPILOT_TRANSCRIPTION_DIARIZATION = "mock"
$env:COPILOT_TRANSCRIPTION_STORAGE_DIR = "$PWD\.local-demo\meetings"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1
```

Окно 2 — worker. Те же переменные, та же БД, что у demo (`127.0.0.1:55432`, см. Start-LocalDemo.ps1):

```powershell
cd backend
$env:COPILOT_DATABASE_URL = "<тот же COPILOT_DATABASE_URL, что в Start-LocalDemo.ps1>"
$env:COPILOT_ENVIRONMENT = "development"
$env:COPILOT_TRANSCRIPTION_PROVIDER = "mock"
$env:COPILOT_TRANSCRIPTION_DIARIZATION = "mock"
$env:COPILOT_TRANSCRIPTION_STORAGE_DIR = "$PWD\..\.local-demo\meetings"
$env:COPILOT_TRANSCRIPTION_WORK_DIR = "$PWD\..\.local-demo\transcription-work"
.\.venv\Scripts\python.exe -m copilot_api.transcription worker
```

Дальше: http://127.0.0.1:5173 → вход `demo` / `demo@example.test` / `local_demo_password_only` → **Встречи**.
1. Загрузите любой синтетический WAV не короче 60 с. Например, тон из `backend/tests/rc8_audio_fixtures.py` или файл, который делает скрипт из п. 3.
2. Выберите «Хранить 72 ч для прослушивания» и отметьте согласие.
3. Откройте встречу: подтвердите пункт протокола, нажмите таймкод (плеер перейдет к фрагменту), сделайте экспорт `.md`, удалите встречу.

Остановка: `Ctrl+C` в окне worker (задача вернется в очередь без штрафа), затем `Stop-LocalDemo.ps1`.

## 3. Автоматическая проверка без браузера

При запущенных API и worker:

```bash
cd backend
COPILOT_DEMO_PASSWORD=local_demo_password_only python scripts/rc8_vertical_slice.py \
  --base-url http://127.0.0.1:8000 --organization demo --email demo@example.test
```

В PowerShell: `$env:COPILOT_DEMO_PASSWORD="local_demo_password_only"; python scripts\rc8_vertical_slice.py`.

Скрипт выводит JSON шагов без текста расшифровки: `login`, `create`, `upload`, `READY`, `transcript`, `minutes`, `audio_range` 206, `export`, `delete`, проверка 404. Код выхода 0 — все шаги прошли.

## 4. В браузере (Playwright)

```bash
cd frontend
E2E_MEETINGS_LIVE=1 npx playwright test e2e/meetings-live.spec.ts
```

Тест сам генерирует синтетический WAV. Он проходит весь путь в desktop- и mobile-профиле: вход → загрузка → ожидание `Готово` → метка `MOCK STT` → подтверждение пункта → переход по таймкоду (`audio.currentTime > 0`) → удаление. Без `E2E_MEETINGS_LIVE=1` тест пропускается.

## 5. Результат прогона 14.12.2026

Стенд Claude: PostgreSQL 16, uvicorn, worker с изоляцией `subprocess`, Vite, Chromium из Playwright.

| Проверка | Результат |
|---|---|
| `rc8_vertical_slice.py`, 60 с WAV | все шаги OK, обработка ≈ 2 с: 7 сегментов, 1 решение, 2 поручения |
| `meetings-live.spec.ts` desktop | passed |
| `meetings-live.spec.ts` mobile (Pixel 7) | passed |
| Пик RSS дерева worker (родитель + дочерний процесс + ffmpeg), mock | ≈ 122 МБ |
| RSS API | ≈ 117 МБ |

Живой прогон нашел и закрыл дефект: worker без web-приложения не регистрировал таблицы `organizations` и `users` (`NoReferencedTableError`). Есть regression-тест.

## 6. Ресурсы

| Компонент | CPU | RAM | Диск |
|---|---|---|---|
| API (без изменений, + потоковая загрузка) | как раньше | +0 (загрузка идет потоком по 1 МБ) | том аудио: ≤ квота владельцев |
| worker, mock или облачный STT | 1 vCPU | `mem_limit 768m`; фактически ≈ 120–150 МБ | tmpfs 1 ГБ: FLAC 16 кГц ≈ 115 МБ/ч + один фрагмент |
| worker, локальный faster-whisper `small` CPU int8 | 2–4 vCPU | ≈ 1,6 ГБ + резерв 1 ГБ | + веса ≈ 0,5 ГБ |
| worker, `large-v3-turbo` CUDA | GPU ≥ 6 ГБ VRAM | ≈ 3,5 ГБ | + веса ≈ 1,6 ГБ |

На VPS 2 vCPU / 4 ГБ — только mock (dev) или облачный провайдер. Локальная модель — на отдельном узле (RC8.5). Реальные цифры дает бенчмарк `docs/architecture/MEETING_TRANSCRIPTION_BENCHMARK.md` на вашем железе.
