# Локальное demo-окружение Windows

Предназначено для локальной проверки владельцем без VPS и реальных внешних API. Используются существующие `infra/compose.dev.yml`, PostgreSQL 17, `mock_vertical_slice_server.py`, Vite и synthetic seed. RC3 artifacts и production configuration не изменяются.

## Запуск

Из корня репозитория в Windows PowerShell:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1
```

Launcher:

- создает отдельный Compose project `copilot-local-demo` и публикует PostgreSQL только на `127.0.0.1:55432`;
- применяет Alembic migrations и создает synthetic user;
- запускает FastAPI на `127.0.0.1:8000` с mock IMAP/GigaChat;
- запускает Vite на `127.0.0.1:5173` и открывает браузер;
- не запускает Redis/Qdrant и automatic scheduler;
- использует только локальные synthetic passwords, не production secrets.

Адрес: **http://127.0.0.1:5173**

Вход:

- организация: `demo`;
- email: `demo@example.test`;
- локальный synthetic password: `local_demo_password_only`.

На странице интеграций можно подключить Яндекс Почту с любыми явно synthetic credentials, выполнить verify и синхронизировать два mock письма. Для календаря доступны connect → CalDAV verify → выбор `DEMO: Рабочий календарь` → sync; страница `/calendar` показывает day/week, ближайшие встречи и synthetic conflict. Реальные mailbox/calendar не вызываются. Dashboard содержит явно обозначенные DEMO/mock данные.

Раздел `/search` выполняет on-demand incremental/rebuild и semantic search с повторной PostgreSQL-проверкой. Раздел `/assistant` отвечает через mock RAG с citations, follow-up history и insufficient-context state. История диалога находится только в памяти demo-процесса и не сохраняется после перезапуска. Перед вопросами по новым документам нажмите «Обновить индекс»; постоянной background indexing queue нет. Реальные GigaChat Embeddings/completions не вызываются.

## Остановка

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Stop-LocalDemo.ps1
```

Команда останавливает только backend/frontend processes из `.local-demo/*.pid` и выполняет Compose `down` **без `-v`**. Named PostgreSQL volume сохраняется; повторный запуск восстанавливает локальные данные.

## Диагностика

- Backend health: `http://127.0.0.1:8000/healthz`.
- Backend readiness: `http://127.0.0.1:8000/readyz`.
- Logs: `.local-demo/backend.*.log` и `frontend.*.log`; каталог исключен из Git/Docker context.
- Не использовать реальные пароли или письма в demo. Не передавать logs с чувствительными данными в Issues/chat.

Если порт занят или предыдущий процесс остался, остановить demo через Stop script и проверить Docker/processes. Не удалять volume для обычного restart.
