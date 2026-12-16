# Локальное demo-окружение Windows

Предназначено для локальной проверки владельцем без VPS и реальных внешних API. Используются существующие `infra/compose.dev.yml`, PostgreSQL 17, `mock_vertical_slice_server.py`, Vite и synthetic seed. RC3 artifacts и production configuration не изменяются.

## Запуск

Из корня репозитория в Windows PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1
```

Launcher:

- создает отдельный Compose project `copilot-local-demo` и публикует PostgreSQL только на `127.0.0.1:55432`; если порт занят, используйте `-PostgresPort 55435` (или другой свободный), не останавливая чужие контейнеры;
- применяет Alembic migrations и создает synthetic user;
- запускает FastAPI на `127.0.0.1:8000` с mock IMAP/GigaChat, PostgreSQL semantic outbox/worker и in-memory mock vector store;
- запускает telegram-service и отдельный mock transcription worker; внешние Telegram/STT API не вызываются;
- запускает Vite на `127.0.0.1:5173` и открывает браузер;
- не запускает Redis/Qdrant, automatic scheduler, E5 и real external API;
- использует только локальные synthetic passwords, не production secrets.

Адрес: **http://127.0.0.1:5173**

Вход:

- организация: `demo`;
- email: `demo@example.test`;
- локальный synthetic password: `local_demo_password_only`.

На странице интеграций можно подключить Яндекс Почту с любыми явно synthetic credentials, выполнить verify и синхронизировать два mock письма. Для календаря доступны connect → CalDAV verify → выбор `DEMO: Рабочий календарь` → sync; страница `/calendar` показывает day/week, ближайшие встречи и synthetic conflict. Реальные mailbox/calendar не вызываются. Dashboard содержит явно обозначенные DEMO/mock данные.

Раздел `/search` выполняет on-demand incremental/rebuild и semantic search с повторной PostgreSQL-проверкой. Изменения RC8 meetings атомарно создают PostgreSQL outbox jobs, которые demo worker обрабатывает через mock embeddings/vector store. Векторы в demo находятся в памяти и автоматически восстанавливаются из PostgreSQL при запуске до перехода backend в ready; неизменные источники повторно не индексируются при сохранном индексе. Раздел `/assistant` отвечает через mock RAG с citations, follow-up history и insufficient-context state. История диалогов и citations сохраняются в PostgreSQL с owner isolation, TTL и retention limits. Реальные GigaChat Embeddings/completions не вызываются.

Telegram card использует mock transport: создайте link token, откройте mock `/start`, подтвердите привязку и отправьте test notification. Сообщения записываются только в PostgreSQL `telegram_mock_messages` и отображаются в demo UI. Meeting upload/transcription использует mock provider; synthetic audio не покидает локальное окружение.

## Остановка

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Stop-LocalDemo.ps1
```

Команда останавливает только backend/frontend/telegram/transcription processes из `.local-demo/*.pid` и выполняет Compose `down` **без `-v`**. Named PostgreSQL volume сохраняется; повторный запуск восстанавливает локальные данные и assistant history.

## Диагностика

- Backend health: `http://127.0.0.1:8000/healthz`.
- Backend readiness: `http://127.0.0.1:8000/readyz`.
- Logs: `.local-demo/backend.*.log`, `frontend.*.log`, `telegram.*.log` и `transcription.*.log`; каталог исключен из Git/Docker context.
- Не использовать реальные пароли или письма в demo. Не передавать logs с чувствительными данными в Issues/chat.

Если порт занят или предыдущий процесс остался, остановить demo через Stop script и проверить Docker/processes. Не удалять volume для обычного restart.
