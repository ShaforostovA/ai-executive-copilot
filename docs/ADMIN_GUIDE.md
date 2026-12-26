# Руководство администратора

## Действующая установка LITE · 26.12.2026

[Команды владельца и откат](LITE_OWNER_UPDATE.md). Начните с Backup в рабочей копии preferences. Не запускайте Account повторно. Режим Яндекса включается отдельным действием EnableYandexRead после проверки приложения. Серверное разрешение модулей выдаёт только системный администратор. Пользователи сохраняют собственные пароли приложений и подтверждают фоновое чтение самостоятельно.

## Обновление личного времени · 25.12.2026

См. [порядок обновления установленного LITE и отката](PREFERENCES_UPDATE.md). Версия БД остаётся `lite_20261223_01`. Поля расширяют JSON пользователя, массового преобразования данных нет. При изменении версии tzdata синхронизируйте каталог `frontend/src/lib/iana.json` с `services.work_time.ZONES`. Он содержит идентификатор, русское название города из ICU/CLDR с уточнениями, код территории и основное имя из tzdata. Лицензия включена в `frontend/public/NOTICE-timezones.txt`. Правила времени на клиенте обеспечивает Intl браузера, на сервере ZoneInfo. Если пояс недоступен на устройстве, обновите браузер.

## LITE · 24.12.2026

[Порядок установки, резервирования и отката](VPS_LITE_DEPLOYMENT.md). [Роли](SYSTEM_SETTINGS.md) · [правила](FEATURE_MANAGEMENT.md) · [метрики](RESOURCE_MANAGEMENT.md) · [подготовка ИИ](AI_PROVIDERS.md). При отсутствии свежих измерений проверьте `systemctl status copilot-metrics.service` и доступность read-only каталога внутри API. При нехватке диска перенесите зашифрованные резервные копии на отдельное хранилище, прежде чем запускать дополнительные задания. Не добавляйте Docker socket в API.

## [Закрытый VPS](CLOSED_VPS.md)

Сервер пока не развёрнут. Перед установкой использовать порядок диагностики, закрытого запуска, настройки резервирования и отката.

[Текущий запуск и администраторский отчёт по владельцам](LIVE_TECHNICAL_CHECK.md). Команда `py -3.13 infra/scripts/local_live.py usage` читает журнал работающего локального API. При переносе копируйте весь pilot_budget вместе с usage и блокировками. При повторном user старые сессии учётной записи отзываются.

[Порядок подключения и согласования сервисов](OWNER_ACTIVATION.md) · [Протокол восстановления и ограничения комплекта 22 декабря](ACCEPTANCE_22DEC.md).

Для ноутбука начните с [локального LIVE](LOCAL_LIVE.md). Там описаны запуск, остановка, смена подсети, профиль LOCAL_SPEECH без облачного анализа, FULL, резервирование ключей и проверка моделей. При переносе копии проверьте имя проекта, тома и доверие к CA до создания пользователя. Команда user может сбросить пароль существующего пользователя.

## Рабочее пространство без демонстрационных данных

Начните с [локального LIVE](LOCAL_LIVE.md). Там приведены команды init, check, start, user, stop, настройка локального TLS и ограничений на обращения к провайдерам. Сборка запускается из исходников. Старые offline-пакеты не включают новые миграции. Не переключайте базу DEMO в LIVE.

Новые миграции после v1_20261216_0001 добавляют настройки карточек и завершение поручений, разрешённые чаты, затем параметры импорта IMAP. Единственная актуальная вершина — v1_20261217_0003. Перед обновлением остановите запись и фоновые задачи, сохраните согласованные копии PostgreSQL, файлов встреч, индекса, тома pilot_budget и конфигурации с исходными ключами. Проверьте pg_restore в отдельной БД и счётчики пользователей, записей и сегментов. Откат схемы удаляет новые поля. Для возврата используйте согласованный снимок и соответствующие образы, сверьте журнал попыток с провайдером до возобновления обработки. Пробный downgrade допустим на копии.

Актуальные команды не выполняют deployment или платные вызовы без явного решения владельца. Точное состояние проверок — `CURRENT_STATE.md`, production resources — `PRODUCTION_PROFILES.md`.

## 1. Локальный demo

Требования: Windows PowerShell, Docker с Compose, Python 3.13, Node/npm, ffmpeg/ffprobe и свободные порты 8000/5173. PostgreSQL по умолчанию использует 55432; при конфликте выберите другой порт, не останавливая чужие services.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1 -PostgresPort 55435
```

Launcher проверяет dependencies/ports, запускает PostgreSQL 17, API, frontend, notification/Telegram mock и transcription worker, применяет migrations, создает synthetic user и восстанавливает in-memory semantic index из PostgreSQL. Тяжелые модели и внешние API не загружаются/не вызываются.

- URL: `http://127.0.0.1:5173`
- Organization: `demo`
- Email: `demo@example.test`
- Synthetic password: `local_demo_password_only`
- Logs/PID/audio: `.local-demo/` (ignored, не передавать в Git/release).

Остановка без удаления данных:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Stop-LocalDemo.ps1
```

Не используйте `down -v`. Повторный запуск сохраняет users, sources, meetings, notifications и dialogs. Для Qdrant-enabled development используйте `infra/compose.dev.yml`; основной launcher явно использует in-memory vector store.

## 2. Production secrets и initial user

Скопируйте `.env.example` только в защищенный env вне репозитория и установите `chmod 600`. Замените все placeholders независимыми secrets. Сохраните Fernet key отдельно в secret manager: он нужен для decrypt после restore. Никогда не запускайте DEMO seed в production.

После successful migrations создайте пользователя через `backend/scripts/create_initial_user.py`, передавая admin secrets только через защищенную env-сессию. Не печатайте пароль в logs/command history. Подробности: `PRODUCTION_RUNBOOK.md`.

## 3. Подключение настоящих интеграций

- **Yandex IMAP:** технический mailbox, read-only папка allowlist, отдельный app password, controlled verify/sync. См. `LIVE_INTEGRATION_SMOKE.md` и `LIVE_ACCEPTANCE_TESTING.md`.
- **Yandex CalDAV:** отдельный app password, verify, explicit calendar selection и sync. См. `CALENDAR_LIVE_ACCEPTANCE.md`.
- **GigaChat:** credentials только через защищенный env; limits и controlled live limit обязательны. Используются structured analysis, assistant и optional minutes. См. `GIGACHAT_PROVIDER.md`.
- **Telegram:** bot token через env, live transport только после `TELEGRAM_LIVE_ACCEPTANCE.md`; mock transport запрещен как live evidence.
- **Local STT/E5:** optional dependencies устанавливаются только на dedicated worker/compute node. Модели размещаются заранее и монтируются read-only; production downloads запрещены.

Live credentials, платные API и scheduler включаются только после отдельного разрешения владельца. Mock tests не заменяют live acceptance.

## 4. Deployment profiles

- Minimal VPS 2 vCPU/3.8 GiB: `compose.prod.yml + compose.vps-4gb.yml`; тяжелые модули выключены.
- Full: `compose.prod.yml + compose.telegram.yml + compose.transcription.yml + compose.full.yml`; предварительная оценка 4 vCPU/8 GiB, не текущий VPS.
- Separate compute: `compose.compute-worker.yml`; нужны внешний PostgreSQL и действительно общий audio filesystem с одинаковыми paths/permissions.

Команды, limits и prerequisites: `PRODUCTION_PROFILES.md`. Не публикуйте PostgreSQL, Qdrant или worker ports; публичным entrypoint остается Caddy 80/443. Production full profile требует подтвержденный GigaChat embedding dimension и совместимый model fingerprint.

## 5. Health, очереди и ресурсы

Проверяйте `/healthz` и `/readyz`. Readiness включает PostgreSQL и, при semantic mode, Qdrant collection/model metadata. Используйте `docker compose ps`, `docker stats`, `docker inspect` и aggregate queue queries из `PRODUCTION_PROFILES.md`.

Не считайте Docker healthcheck полным supervisor: transcription watchdog и restart behavior проверяются отдельно. Не увеличивайте attempts/concurrency при росте FAILED/RETRY без диагностики.

## 6. Backup/restore

Перед upgrade:

```bash
ENV_FILE=/secure/copilot.env infra/scripts/backup_postgres.sh /secure/backups
```

Проверяйте SHA-256 и restore на отдельной БД. `infra/scripts/restore_postgres.sh` перезаписывает данные и требует `RESTORE_CONFIRM=yes` после отдельного подтверждения. Проверьте Fernet decrypt, migrations, `/readyz`, login и tenant isolation. Audio backup/retention и off-VPS копии настраиваются отдельно от PostgreSQL dump.

Qdrant можно перестроить из PostgreSQL. Для production используйте controlled per-owner `POST /api/v1/semantic/index`, оценив embedding budget. Automatic paid startup backfill запрещен.

## 7. Upgrade/rollback

1. Зафиксируйте SHA, image IDs/digests, Alembic head и проверенный backup.
2. Проверьте migrations на копии существующих данных и все обязательные smoke scenarios.
3. Запускайте one-shot migrate до API/workers и дождитесь healthy state.
4. При ошибке верните предыдущие immutable images без `down -v`.
5. Не выполняйте автоматический DB downgrade; используйте forward-fix или отдельный согласованный restore.

Offline images/archive/checksums и import проверяются через `infra/scripts/build_offline_release.sh` и `infra/scripts/offline_load.sh`. Релизный tag и VPS deployment создаются только по решению владельца.

## 8. Установка v1.0.0-rc.1 без доступа к registry

На доверенном Linux/amd64 с Docker, Compose v2, Bash, Python 3, tar и coreutils подготовьте отдельный каталог. Перенесите туда только три файла поставки и три соседних файла .sha256. Сверьте хеши с независимой записью из MR. Возьмите загрузчик из проверенного checkout того же SHA. Загрузка меняет локальные Docker tags, поэтому заранее сохраните ID и резервные теги предыдущих образов.

```bash
set -euo pipefail
version=v1.0.0-rc.1
bash /trusted/infra/scripts/offline_load.sh "$version" --verify-import
mkdir "app-$version"
tar -xzf "copilot-release-$version.tar.gz" -C "app-$version"
cd "app-$version"
```

Загрузчик проверяет три SHA-256, вложенный manifest, семь image ID и linux/amd64. Без флага он ожидает файлы в /tmp и устанавливает приложение в /opt/copilot-staging. Не запускайте оба варианта подряд. На существующей установке сохраните прежний Compose project name через COMPOSE_PROJECT_NAME, чтобы не потерять связь с volumes при смене каталога.

После согласования развертывания укажите APP_VERSION=v1.0.0-rc.1 во внешнем env, сохраните прежний Fernet key и выполните разделы 6–7. Выберите [профиль](PRODUCTION_PROFILES.md), проверьте config и запустите его с --pull never --no-build. Проверьте код возврата migrate, /readyz, вход, данные и состояние workers. На новом экземпляре создайте пользователя по разделу 2. Загрузка образов работает offline. Реальные интеграции и публичный TLS могут требовать сети.
