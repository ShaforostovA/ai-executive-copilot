# Закрытый серверный стенд

## Выбор установщика

Для нового малоресурсного сервера используйте [отдельный LITE](VPS_LITE_DEPLOYMENT.md). Он ещё не допущен к установке. Дальнейшие сведения относятся к прежнему кандидату. Его BUILD_VERIFIED нельзя использовать для нового кода.

## Фактическое состояние

**Не развёрнут.** Соединение с подтверждённым новым IP на предполагаемом порту 22 отклонено локальной средой до SSH-аутентификации. Операционная система, доступные ресурсы, занятые порты, Docker, наличие данных и приложений на VPS не проверены. Изменений на сервере нет. Домен и www при последней проверке A-записей указывали на новый адрес. Проверка DNS не подтверждает доступность приложения. Входной файл CODEX_VPS.txt отсутствовал в доступном корне. Перед установкой необходимо сверить его требования.

Код приложения 4b00d48, исходный срез с документацией 66e0d8024c747d75b133467a1a38f2ecf9c2032e. Конфигурация закрытого режима и резервирования добавлена в 88efdd4. Код frontend и backend остался прежним. Для поставки собрать новый комплект из чистого финального SHA с этой конфигурацией. Идентификатор closed-66e0d80 используется для локальных имён образов и проекта. Подлинный SHA брать из проверенного manifest. Старые архивы не использовать.

## Проведённые локальные проверки

- Два варианта Compose config (обычный и с ограничениями 4 ГБ), отсутствие публикации БД и API, отключение внешних компонентов, нулевые лимиты и том pilot_budget. Включено restart unless-stopped для длительно работающих сервисов. Задания миграции и настройки прав завершаются однократно.
- Playwright Chromium, ширины 1440 и 390. Production PWA открывалась на локальном HTTP loopback через тестовый прокси к настоящему API по HTTPS с проверкой сертификата. На отдельной новой базе PostgreSQL 16 применены миграции, созданы два временных пользователя без заполнения DEMO. Проверены пустой кабинет LIVE, перезагрузка страницы, разные настройки пользователей, сессии после перезапуска API, выход и healthz/readyz. Удалённый HTTPS, Caddy и перезагрузка VPS не проверены.
- Синтаксис backup_closed.sh и восстановление архива бюджета проверены локально. Пустой и заполненный журналы приняты, неверный ID, отрицательный счётчик и повреждённый архив отклонены. Docker, systemd и проверка восстановления PG17 на сервере остаются открытыми.

## Порядок ввода в эксплуатацию

1. Сверить SSH host key с панелью нового VPS. Из корня в обычном Windows PowerShell выполнить `& .\.release-smoke\closed-66e0d80\Check-NewVps.ps1`. Скрипт хранится локально. Ввести пароль только в SSH. Отчёт private-preflight-*.txt остаётся в закрытом каталоге. При обнаружении чужих данных, служб, контейнеров, образов с совпадающими именами или занятых сетей остановиться и согласовать конфликт. Не изменять SSH, firewall, DNS или существующие приложения.
2. Проверить ОС и её поддержку, linux/amd64, не менее 2 vCPU и 3,8 GiB памяти, дополнительный резерв на восстановление PostgreSQL, дисковую ёмкость под образы, БД и ежедневные копии, свободные 127.0.0.1:8443 и 172.30.0.0/24. Проверить доступность 80 и 443 без их занятия. Выбрать профиль по факту. Нужны Docker Engine, Compose с поддержкой !override и !reset, Bash, Python 3, flock, systemd. Установку согласованных зависимостей выполнять только после диагностики ОС.
3. До установки проверить Linux 3.13, одноразовые PostgreSQL 17 и Qdrant, восстановление индекса, CI и зависимости. Выполнить новый build_offline_release.sh с именем closed-66e0d80. Сверить семь linux/amd64 образов, SHA-256, commit, image IDs, импорт offline_load.sh --verify-import, Alembic v1_20261217_0003 и запуск без сети на чистом стенде. Не переносить модели и исходные рабочие данные. Не использовать проверку загрузки на занятом Engine с совпадающими тегами.
4. Для новой установки в /opt/copilot-closed подготовить отдельный закрытый файл /etc/copilot-closed/closed.env с правами 0600. APP_VERSION=closed-66e0d80, POSTGRES_DB=closed, POSTGRES_USER=closed, DOMAIN=localhost, ACME_EMAIL=local@example.invalid, независимые случайные POSTGRES_PASSWORD и CREDENTIAL_ENCRYPTION_KEY формата Fernet. Защитить отдельную копию файла и тома caddy_data. Не выводить секреты, не перезаписывать существующие настройки.

~~~bash
cd /opt/copilot-closed
stack=(docker compose --env-file /etc/copilot-closed/closed.env -p copilot-closed-66e0d80 -f infra/compose.prod.yml)
# Только для подтверждённого профиля с 4 GiB
# stack+=(-f infra/compose.vps-4gb.yml)
stack+=(-f infra/compose.closed.yml)
"${stack[@]}" config --quiet
"${stack[@]}" up -d --no-build --pull never --wait --wait-timeout 200
"${stack[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt /etc/copilot-closed/root.crt
sha256sum /etc/copilot-closed/root.crt
~~~

5. Создать первого пользователя в защищённом интерактивном терминале на VPS. Повтор для существующего адреса сменит пароль и отзовёт сессии. Использовать отдельную учётную запись для тестирования изоляции.

~~~bash
(
  set -eu
  export COPILOT_ADMIN_ORGANIZATION_SLUG=local-live COPILOT_ADMIN_ORGANIZATION_NAME=Closed
  read -rp 'Email: ' COPILOT_ADMIN_EMAIL
  read -rsp 'Password (12+): ' COPILOT_ADMIN_PASSWORD
  echo
  export COPILOT_ADMIN_EMAIL COPILOT_ADMIN_PASSWORD
  "${stack[@]}" exec -T -e COPILOT_ADMIN_EMAIL -e COPILOT_ADMIN_PASSWORD -e COPILOT_ADMIN_ORGANIZATION_SLUG -e COPILOT_ADMIN_ORGANIZATION_NAME api python backend/scripts/create_initial_user.py
)
~~~

6. Использовать SSH-туннель `ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8443:127.0.0.1:8443 -p ПОРТ ПОЛЬЗОВАТЕЛЬ@НОВЫЙ_IP` с подтверждёнными параметрами. Порт на ноутбуке должен быть свободен. Перенести только публичный root.crt по SSH, сверить SHA-256 и настроить доверие в отдельном профиле браузера. Адрес через туннель https://localhost:8443, организация local-live. Домен публично не открывается. Проверить /healthz, /readyz, пустой LIVE, две сессии и сохранность после перезапуска. Не подключать внешние аккаунты. Контейнеры БД и API находятся только во внутренней сети, журнал COPILOT_AI_USAGE_DIR доступен в томе pilot_budget. Нет задач рассылки, индексирования и обработки аудио.

## Резервирование и откат

Только для закрытого профиля без аудио и Qdrant. Перед установкой systemd проверить отсутствие одноимённых служб и достаточный запас ресурсов. Запустить проверку вручную. Не включать таймер при ошибке.

~~~bash
cd /opt/copilot-closed
bash infra/scripts/backup_closed.sh
systemd-analyze verify infra/copilot-closed-backup.service infra/copilot-closed-backup.timer
install -m 0644 infra/copilot-closed-backup.service infra/copilot-closed-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now copilot-closed-backup.timer
systemctl list-timers copilot-closed-backup.timer
~~~

Каждый день после 03:15 UTC создаются pg_dump и архив всего pilot_budget. Проверяются SHA-256, извлечение журнала и счётчиков, восстановление в одноразовом контейнере с тем же ID PostgreSQL без сети и без рабочих томов, версия схемы и чтение таблицы пользователей. Принимаются только каталоги с VERIFIED в /var/backups/copilot-closed. Контроль ошибок через journalctl -u copilot-closed-backup.service. Автоматического удаления нет. Следить за местом и переносить проверенные копии в защищённое хранилище вне VPS. Ключи хранить отдельно. При подключении новых сервисов пересмотреть комплект резервирования.

Для отката первой установки остановить установленный таймер и выполнить `"${stack[@]}" stop` в той же оболочке. Закрыть туннель. Не удалять тома и не применять prune. При восстановлении выбрать проверенный снимок, сверить SHA256SUMS, восстановить PostgreSQL в отдельный новый проект с исходным ключом и отдельной копией pilot_budget. Сопоставить актуальные лимиты и незавершённые попытки до возобновления запросов. Оригинал сохранить до успешной проверки.
