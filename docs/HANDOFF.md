# Handoff — координация Kimi и Claude

## 26.12.2026 · Передача владельцу

Ветка `feat/kimi/preferences-wizard` в `.release-smoke/preferences`. Точка входа — [LITE_OWNER_UPDATE.md](LITE_OWNER_UPDATE.md). Не трогать исходные lite23 и recovery. Первое действие владельца — Backup обновлённым клиентом. Затем новый Build, точный MR/CI, UpdatePreferences и VerifyPreferences. Подготовка чтения Яндекса выполняется отдельно. Реальные внешние API, VPS и рабочие БД не использовались. В песочнице запрещён доступ к конфигурации desktop-linux, недоступен npm audit. Результаты локальных тестов и ограничения перечислены в инструкции.

## 25.12.2026 · feat/kimi/preferences-wizard

Рабочая копия `.release-smoke/preferences` создана от `8a54dbe1`. Изменения `f54da18`, `2110bf0`, `066150c`. [Проверки, ограничения и команды](PREFERENCES_UPDATE.md). Не переносить PASS старой версии. Для исходной установки обнаружен локальный отпечаток CA, совпадающий с локальным публичным сертификатом. Состояние удалённой системы из песочницы не подтверждено. До нового Build, CI и резервной копии не переключать сервисы. Команды первоначальной установки для обновления не подходят.

## MR !52 · проверка PKCS8 в тесте публичного CA

В c715ae1a3ef80e62162477b59925e845b16b6896, backend/tests/test_local_live.py, строка 19, AST подтверждает отдельный литерал с одним заголовком формата (27 символов, тело отсутствует). Это отрицательный пример проверки GIGACHAT_CA_BUNDLE. Файл до исправления идентичен в c715ae1 и 4e34b0f. В локальной истории от f5d17f4 маркер добавлен только в c715ae1. В локальной ветке назначения 148f834 этот коммит уже присутствует, фактическое состояние GitLab проверяется отдельно. Отзыв реквизитов не требуется.

Файл .gitleaksignore содержит ровно один [отпечаток Gitleaks](https://github.com/gitleaks/gitleaks#gitleaksignore) с полным SHA, путём, идентификатором правила PKCS8 private key и строкой. Он относится только к разобранному историческому примеру. Другие коммиты и строки проверяются, правило активно. Текущий тест создаёт одноразовый ключ, проверяет конкретную причину отказа и удаление временного файла. Приложение, сканер, глубина истории и условие Deploy не менялись.

Локально 26 тестов файла пройдено. Backend без integration дал 359 passed, 4 skipped, одно предупреждение Starlette. Ruff и compileall пройдены. В песочнице glab не видит авторизацию, Docker Desktop недоступен. После отправки новой ревизии запустить `.\infra\ci\Check-LiteCI.ps1` в lite23. Нужны SECRET_DETECTION_CLEAR и CI_OK для точного HEAD. Если анализатор не применил отпечаток, остановиться и сверить версию анализатора, путь и gitleaks_rule_id без публикации отчёта. Не расширять исключение. Для установки заново получить BUILD_VERIFIED по [инструкции](VPS_LITE_DEPLOYMENT.md).

## MR !52 · backend:test:postgresql после 7be8295

Явные alias postgres и qdrant исправляют обращение к короткому имени образа с namespace. Runner менять не требуется. DNS старой job не подтверждён напрямую. Локально пройдены пять проверок readiness на loopback и имитациях ошибок, проверка YAML и обработка тестовых security reports. В песочнице glab не видит авторизацию, GitLab HTTPS и Docker Desktop недоступны. Из lite23 команда `.\infra\ci\Check-LiteCI.ps1 -Original` проверяет старый pipeline и ожидаемо сообщает о его сбое. Без ключа проверяет последний pipeline MR !52 для локального HEAD. В обоих случаях вывод ограничен статусами и признаками ошибок. Для нового SHA использовать [процедуру Build и Publish](VPS_LITE_DEPLOYMENT.md), проверить новый CI до установки. Origin в lite23 указывает на локальный bundle.

## 24.12.2026 · Продолжение LITE после 2908288

Сохранить каталог offline-lite-2908288b651b для Benchmark. Выполнить [короткую проверку и новый Build](RESOURCE_BENCHMARK.md) с открытой крышкой. При ошибке смотреть последний events.jsonl и last.json. Без BUILD_VERIFIED установку не начинать. Доступ к Docker Desktop из песочницы ограничен.

## 24.12.2026 · продолжение в .release-smoke/lite23

[Точное состояние и ограничения](CURRENT_STATE.md) · [команды](VPS_LITE_DEPLOYMENT.md). Рабочая ветка feat/kimi/lite-settings создана от проверенного candidate22 148f834. Не сбрасывать основную копию и не переносить поверх неё патч 21 декабря. origin у candidate22 локальный. Для публикации предусмотрена отдельная проверяемая операция Publish в GitLab. MR !50 оставлен без изменений.

- [x] PostgreSQL, права, мастер и настройки, модульная политика, контур SpeechKit и GigaChat, контроль согласия.
- [x] Закрытая конфигурация LITE, скрипты владельца, тест изоляции и отрицательные проверки Compose.
- [x] Локальный HTTPS и restart временного PostgreSQL с пустым LIVE, тестовые провайдеры, браузер, dump/restore тестовых данных.
- [ ] В PowerShell владельца запустить `& .\.release-smoke\lite23\infra\lite\ClosedVps.ps1 -Action Build`. Проверить benchmark.json, SHA и четыре образа. Не применять PASS 148f834.
- [ ] Открыть отдельный MR и дождаться CI с чистым отчётом Secret Detection. Зарегистрировать изменение API и миграции в GitLab при восстановлении доступа.
- [ ] Только после подтверждения ресурсов и успешного Check переходить к Deploy, Account, Backup и Tunnel. Продолжить по списку в CURRENT_STATE. Не включать реальные интеграции без выделенного разрешения.

## [Закрытый VPS](CLOSED_VPS.md)

Профиль закрытого VPS и резервирование сохранены в 88efdd4. Сервер не изменён. Нужны отсутствующий CODEX_VPS.txt, доступ к SSH нового узла, Linux и Docker, проверка конфликтов и полный тест поставки. Сначала проверить private-preflight-*.txt в .release-smoke/closed-66e0d80. Не накладывать старый патч.

## Продолжение 22.12.2026 · код 4b00d48

[Текущий протокол](LIVE_TECHNICAL_CHECK.md). В .release-smoke/candidate22 есть новые коммиты поверх a44ba51, старый bundle их не содержит. Основной проект содержит совпадающие файлы при HEAD f5d17f4. Не накладывать патчи. Для синхронизации, GitLab, Docker и реальной приёмки нужны права владельца. Текущий черновик MR расположен в .release-smoke/delivery-ai/MR50.md.

## 22.12.2026 · сохранение MR !50

Начать с [отчёта и инструкции восстановления](ACCEPTANCE_22DEC.md) и [действий владельца](OWNER_ACTIVATION.md). Патч 21 декабря уже учтён. Сохранены коммиты в отдельной копии и локальный Git bundle. Основной рабочий каталог не сбрасывать. Для публикации нужны авторизованный glab, новый fetch и проверка fast-forward для feat/kimi/v1-product-completion. Черновик описания в .release-smoke/delivery22/MR50.md. После восстановления Docker проверить, остались ли прежние одноразовые laptop21-jpg, laptop21-jq и сеть laptop21-journey. Не затрагивать действующие базы. Следующий прогон выполнять на новых временных PG17 и Qdrant.

## Передача от 21.12.2026 · MR !50

Ветка feat/kimi/v1-product-completion, локальные d57e049 и f5d17f4 поверх опубликованного 6f4a40c. После прерывания сессии запись .git/index.lock и доступ к Docker API запрещены песочницей. Последующие изменения находятся в рабочем дереве, включая новый backend/tests/integration/test_daily_journey.py. При возобновлении проверить git status и сохранить изменения отдельными коммитами. Не добавлять входные CODEX_*.md, .release-smoke и приватную конфигурацию. Не публиковать без разрешения.

Итоги, известные ошибки, тексты MR и следующие испытания собраны в [реестре](MVP_REQUIREMENTS_TRACEABILITY.md). Контрольный LIVE остановлен с сохранением томов. Исходная .local-live/.env осталась без изменений. Для разработки на Windows без Docker использовался одноразовый PostgreSQL 16 на случайном loopback-порту. Тесты интеграции очищают БД, поэтому COPILOT_TEST_DATABASE_URL должен указывать только на одноразовый стенд. Проверьте backend/tests/integration/test_daily_journey.py отдельно и весь каталог с COPILOT_TEST_QDRANT_URL. Не направляйте pytest в рабочий LIVE или DEMO.

## Передача от 18.12.2026 · MR !50

Ветка feat/kimi/v1-product-completion. Код 6049e28, подробные проверки в [CURRENT_STATE](CURRENT_STATE.md). Сохраняйте незакоммиченный входной файл владельца вне Git. Локальная отчётность и синтетические снимки до/после находятся в .release-smoke/visual/acceptance-6049e28.zip, просмотр через index.html. Рабочий DEMO на 55435 оставлен владельцу. Порт 55432 занят другим проектом. Для проверок использованы отдельные порты 55550/8050/5174 и TLS 8443.

1. Для локального запуска используйте [LOCAL_LIVE](LOCAL_LIVE.md). В этой рабочей копии init уже выполнен с отключёнными интеграциями. Не заменяйте .local-live/.env. Контрольный FULL в отдельном каталоге был сетево изолирован и не предназначен для эксплуатации.
2. Перед внешней частью получите единое согласование по LOCAL_LIVE. Реальные письма, вызовы GigaChat, отправка Telegram и запись CalDAV не выполнялись. Для старого снимка «Mock invoice» нет доказательства конкретного внешнего происхождения. Исправление проверяет метаданные.
3. Проверьте состояние квоты GitLab и обновите подтверждения на принятом SHA. После визуальной приёмки соберите offline и проверьте восстановление, затем заполните [реестр](MVP_REQUIREMENTS_TRACEABILITY.md) по фактическим результатам. Не используйте ранее выпущенные архивы как текущие.

### Предыдущие передачи

## MR !50 · 17.12.2026

Для приёмки используйте новый пакет по SHA из MR !50 вместо сборки 039616c. В поставку входит общий скрипт `infra/scripts/LocalDemoCompose.ps1`. Копируйте каталог скриптов целиком. На машине проверки порт 55432 занят другим проектом, для демо свободен 55435. Следующий шаг — повторная ручная приёмка по [инструкции](LOCAL_DEMO.md) и восстановление CI.

## Передача v1.0.0-rc.1 · 16.12.2026

Ветка `feat/kimi/v1-product-completion`, база `22738cc8198135f1ff6c4a0d615e2af58ffa4e27`. Исправления приложения и профилей в `4e8753e`, проверка offline-пакета в `f4b3ebe`. Итоговый SHA берите из поля `commit` в manifest и сверяйте с HEAD итогового MR. [Протокол RC](V1_RELEASE_CANDIDATE.md) описывает проверки и ограничения.

На 3d00110 Linux дал 437 passed / 2 skipped, pipeline 3209820778 заблокирован квотой. Последующая правка касается поддержки бинарного маркера sha256sum в загрузчике и документации. Используйте сборку с SHA итогового MR.

Следующие шаги владельца — восстановить минуты GitLab или подключить project runner, повторить pipeline на SHA кандидата, провести разрешённые внешние проверки и принять решение о merge. Тег и VPS не изменялись. Внешние модели не вложены. Для повторной локальной проверки используйте [инструкцию администратора](ADMIN_GUIDE.md). Не переносите рабочие env-файлы и дампы в каталог поставки.

## Исторические записи до финальной проверки RC

Дата: 16.12.2026.

Текущая ветка `feat/kimi/v1-product-completion` основана на принятом `main@22738cc8198135f1ff6c4a0d615e2af58ffa4e27`. Kimi — единственный активный full-stack агент; история и коммиты Claude сохранены. Последний опубликованный browser-verified commit — `2f849a45305679cb8163ec45a87e24a27a580d85`; следующий reliability/recovery commit еще не создан.

Semantic worker получил heartbeat renewal, per-claim `lease_token`, актуальное finish time, запрет поздних complete/retry/fail и recovery без ложного SUCCEEDED. Alembic head — `v1_20261216_0001`. Полный backend+Qdrant regression: **431 passed, 4 intentional/optional skips**; 10 отдельных concurrency серий: **90/90 passed**. Demo `COPILOT_SEMANTIC_RECONCILE_ON_STARTUP=true` восстанавливает in-memory index из PostgreSQL через существующий incremental algorithm; external providers требуют explicit per-owner reconciliation и не запускают automatic paid backfill.

Automatic recovery подтвержден полным restart launcher и браузерным AI-ответом с citation без ручной индексации. Production GigaChat minutes wiring завершен (`a62b67d`), live API не вызывался. Real local faster-whisper-small и E5 extended benchmarks выполнены; метрики и ограничения записаны в `docs/architecture/MEETING_TRANSCRIPTION_BENCHMARK.md` и `docs/LOCAL_EMBEDDING_BENCHMARK.md`. Production profiles и launcher реализованы; production security/backup smoke и full mock orchestration проверены. Следующие задачи: финальный regression на точном SHA, документация, offline RC artifacts и один итоговый MR. VPS, платные API и release tags не изменяются.

## 1. Организация разработки

Ниже сохранена история предыдущих этапов и старая командная модель; актуальные решения находятся в блоке выше и `CURRENT_STATE.md`.

## 2. История MR

- **!10 merged** — offline staging deployment, merge `6890385019ec886e4da3154e42e794de8ed52043`.
- **!11 merged** — общая командная документация, merge `16e6d23bdd50535f351437ca76c1077b01369b46`.
- **!12 merged** — Yandex sync reliability, merge `9a949d2cd6d9cdc0f493647e4b9866a011238a40`.
- **!13 merged** — frontend Yandex integration UI от Claude, merge `4e17efbde0a5f027d848a4e12e32928c520d9858`.
- **!14 merged** — frontend dependency remediation, merge `a1e70f6f124861bd70919e1145729d361f32953e`.
- **!15 merged** — актуальное состояние vertical slice, merge `67bfb336afa529207c0abbc4b477c67dbc44f580`.
- **!16 merged** — integration lifecycle, merge `72504b3c373f401e821a066a2f65bd9fb6453fdc`; конфликт HANDOFF с !15 разрешен с сохранением истории и результатов lifecycle.
- **!17 merged** — independent verification UI, merge `1cc4d75c781de424cc9b4bdb73ef4c36c6d71001`.
- **!18 merged** — Dashboard attention filters, merge `72a7139295bd78703bab527d508997ed56851aec`.
- **!19 merged** — live acceptance protocol, merge `f17afd3e1ff0f990b7e82703b2efc0b988a5f691`.
- **!20 merged** — bounded automatic sync, merge `b2a7358365f2b006e5fd5c8428081b4e0db26a1b`.
- **!21 merged** — MVP candidate handoff, merge `a970aa0eb69a51582256cb36d5b73e0e039cbf40`.
- **!22 merged** — live acceptance regressions и фактический отчет, merge `42565c1c67c56ebb1be84215bd94d634dcdaa433`; MR pipeline `3175214219` и main pipeline `3175233921` успешны, GitHub mirror синхронизирован.
- **!23 merged** — финальная документация live acceptance, merge `b0c14ebd3043aed82ede6cc6abd786fe183ed875`; main pipeline `3175289524` успешен.
- **!24 merged** — persistent live completion limit, merge `c95c5f16c8f58311ca35bc801fa03604261e152e`; pipeline `3176595884` успешен.
- **Текущая ветка** — `feat/kimi/rc3-release-preparation`: Linux CA trust, offline release builder и VPS upgrade/rollback runbook.

Перечисленные pipelines !10–!24 были успешны. Force push, direct push в `main`/GitHub и VPS actions не использовались. Новый релиз/tag не создавался.

## 3. Реализованный lifecycle !16

- `IntegrationStatus.credentials_configured` различает revoked (`NOT_CONFIGURED + false`) и сохраненные, но не проверенные credentials (`NOT_CONFIGURED + true`).
- `POST /api/v1/integrations/yandex/verify` выполняет только IMAP login + read-only `SELECT`, без UID SEARCH/FETCH, GigaChat и AI budget; per-owner rate limit.
- Replace обновляет ciphertext и сбрасывает cursor/`last_sync_at`/stale detail; revoke удаляет ciphertext/provider account.
- IMAP auth failure → `ERROR`, временные IMAP/network failures → `DEGRADED`; AI/provider/budget failures не меняют mailbox status.
- `last_sync_at` обновляется только после полностью успешной sync.
- Connect/verify/sync/revoke используют общий per-owner advisory lock; exception/cancellation освобождает transaction/connection, waiting requests не удерживают pool connection между попытками.
- API_CONTRACT обновлен без нарушения существующих shapes; additive поле может игнорироваться прежним frontend.

Проверки !16: **57 unit + 22 PostgreSQL integration = 79 backend tests**, включая connect→sync→replace, connect→revoke→connect, verify↔revoke race, encryption, AI budget и tenant/owner isolation. Email/app password отсутствуют в ciphertext, responses, safe details и логах verify.

Контракт был заранее зафиксирован в Issues #1–#3; комментарии с реализацией и tests добавлены.

## 4. Предыдущая надежность sync

- Per-message contiguous cursor, idempotent replay и безопасный partial retry.
- AI calls — at-least-once; каждая фактическая provider attempt списывает budget, сохраненный анализ повторно не списывается.
- Concurrent sync не создает duplicate paid analysis; `pool_size=2`, cancellation и post-provider save failure покрыты tests.
- `docs/API_CONTRACT.md` соответствует фактическим HTTP-кодам.

## 5. Automatic sync

Scheduler реализован по `docs/architecture/YANDEX_AUTO_SYNC.md` и Issue #5: bounded asyncio в FastAPI lifespan без Redis/Celery, interval 300s, batch 50, max 2 concurrent, bounded retry/backoff, revoked skip, cancellation/restart safety. Общий per-owner advisory lock покрывает manual/auto и несколько backend instances. `GET /integrations/yandex/scheduler` и frontend показывают enabled/active/interval. Production Compose явно сохраняет auto sync disabled.

Automatic sync покрыта mock tests, но live/production не проверялась и должна оставаться выключенной.

## 6. Live acceptance 09.12.2026

Испытания выполнялись локально на базе `a970aa0eb69a51582256cb36d5b73e0e039cbf40` с отдельной PostgreSQL, technical user/mailbox и выключенным scheduler. Production VPS не изменялся.

### LIVE PASS

- GigaChat OAuth, получение token, HTTPS/TLS и structured output: валидный Pydantic `AttentionItem`, priority/summary/reason/action. Certifi на Windows не доверял цепочке; использовались экспортированные публичные корневые CA Windows через `SSL_CERT_FILE`, validation не отключалась, bundle удален.
- Read-only IMAP smoke и independent verify: `CONNECTED`, `credentials_configured=true`, перед sync `AIRequest=0`. Один transient `WinError 10060` при verify выявил wrapped exception defect; последующий verify успешен.
- Два synthetic письма: 2 sources, 2 analyses, 2 AIRequest в финальном штатном сценарии; разные приоритеты, summary/actions, PostgreSQL, Dashboard, source, search и filters.
- Повторная sync: нет новых sources/analyses/AIRequest и нет повторного completion.
- Третье synthetic письмо при sync budget 2: штатный `429 Analysis request limit exceeded.`, дополнительный provider completion не выполнен; финально 3 sources, 2 analyses, 2 AIRequest.
- Revoke: 204, `NOT_CONFIGURED`, `credentials_configured=false`, `integration_credentials=0`. Скан backend logs не нашел secrets.

### Процессный FAIL

Во время отладки были повторные sync-запуски и очистка записей `AIRequest`. Поэтому фактическое число реальных completions **больше трех, точное значение неизвестно**. Финальные DB counts описывают только последний штатный сценарий и не являются доказательством соблюдения общего лимита. Это нарушение нельзя скрывать за успешным budget test.

Новые реальные completions запрещены. Повторный live run возможен только после отдельного разрешения владельца с новым лимитом; записи usage ledger не очищать.

### Исправления и regression

- `gigachat_smoke.py`: UTF-8 stdout для русского structured output; unit regression с Cyrillic summary/reason/action.
- FastAPI/Starlette: single `BaseExceptionGroup` с `YandexIMAPError` преобразуется в безопасные 502/503 verify/sync вместо internal 500; unit regression для IMAP timeout.
- `frontend/e2e/live-acceptance.spec.ts`: opt-in по локальному ignored `.env.live-acceptance`, без screenshots/traces; в обычном suite пропускается.
- Публичные API shapes/endpoints не изменены; `docs/API_CONTRACT.md` уже описывает фактические ошибки.

### MOCK PASS

- **63 backend unit + 27 PostgreSQL integration = 90**.
- **78 frontend unit**, **18 Playwright passed + 4 live skipped**.
- Ruff, format, compileall, pip check, ESLint, TypeScript, production build, `npm audit 0`.
- Backend/frontend Docker builds, migrations и dev/prod+VPS Compose validation.

Полный desktop/mobile suite требует больше пяти login за минуту. На development-only mock-server для regression использован `COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS=100`; production default 5 сохранен.

### NOT TESTED

Production VPS/deployment, production scheduler и Yandex web deep link (`source_url=null`). Mock tests не заменяют эти проверки. Итоговые MR !22 pipeline `3175214219` и main pipeline `3175233921` успешны; GitHub mirror автоматически синхронизирован с `42565c1c67c56ebb1be84215bd94d634dcdaa433`.

## 7. Безопасное завершение и следующий шаг

`.env.live-acceptance`, CA bundle, Playwright artifacts и одноразовая PostgreSQL удалены; backend/frontend остановлены. Реальные AI calls отключены, scheduler выключен. Владельцу остается отозвать test app password в Yandex ID.

`v0.1.0-rc3` нельзя объявлять безусловно готовым: функциональные live-шаги пройдены, но процессный лимит нарушен. MR !22 объединен после self-review и зеленого CI, main и GitHub mirror обновлены. Владелец принимает отдельное решение о повторном acceptance и release; release tag/deployment запрещены без нового разрешения.

## 8. Persistent live completion limit

Новый limiter в `infrastructure/gigachat/live_acceptance.py` включается только `COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT` в development/test. Counter path не зависит от БД и содержит только version/count. `GigaChatProvider` списывает попытку перед каждым completion POST, включая 401 retry и неуспешные запросы. Lock/atomic replace защищают общий лимит между processes; повреждение или недоступность счетчика блокирует отправку. Production с этой настройкой не запускается.

Standalone smoke обязательно требует limit. Новый run использует новый counter path, удаление counter/AIRequest для получения дополнительных completions запрещено. Подробный протокол и исторический FAIL — `docs/LIVE_ACCEPTANCE_TESTING.md`.

Проверки: **75 unit + 28 PostgreSQL integration = 103 backend tests**, только mock HTTP. Реальные GigaChat/IMAP повторно не вызывались.

## 9. RC3 preparation

`docs/RC3_RELEASE_PREPARATION.md` описывает изменения RC2→RC3, новые safe env defaults, offline artifacts и Linux TLS trust. Public Russian Trusted Root/Sub CA получены из официального источника по HTTPS, signature chain проверен; backend image использует certifi+CA только для GigaChat и не отключает verification. Windows bundle не переносится.

`infra/scripts/build_offline_release.sh` собирает backend/frontend linux/amd64, сохраняет postgres/caddy без пересборки, создает images/source+manifest archives и SHA-256. Финальная сборка выполняется из clean merged main. `docs/RC3_VPS_UPGRADE.md` содержит backup/test restore/off-VPS copy, Fernet/volumes/Caddy preservation, minimal downtime, healthchecks и rollback без `down -v`.

Audit: **77 backend unit + 28 integration = 105**, **78 frontend unit**, **18 Playwright + 4 live skipped**, Ruff/ESLint/TypeScript/build/audit, Docker builds, TLS trust, image env checks, migrations и Compose PASS. RC2↔RC3 Alembic schema не изменилась. Production auto sync=false, memory override 2.25 GiB. Реальные API/VPS/release tag не использовались.

## 10. RC4 Calendar provider

`docs/architecture/YANDEX_CALENDAR.md` и Issue #6 фиксируют official Yandex CalDAV, read-only PROPFIND/REPORT, RFC 4791/5545/6578. Реализованы CalendarProvider, YandexCalDAVClient, MockCalendarProvider, typed models/errors, TZID/UTC/all-day, RRULE/EXDATE/RECURRENCE-ID и sync-token deletion/fallback. Добавлены locked `icalendar`/`python-dateutil`.

Provider contract: **6 passed** на MockTransport, без реального Yandex. Live home discovery/CalDAV responses остаются NOT TESTED. Следующий MR: PostgreSQL persistence, routes, manual/scheduled sync и migration `20261210_0003_rc4_calendar.py`.

## 11. RC4 persistence и scheduler

Migration `20261210_0003_rc4_calendar.py` добавляет calendar_calendars/events/sync_state и source links. Реализованы connect/verify/list/selection/sync/revoke, local events API, conflicts/daily load, per-owner advisory lock и bounded CalendarSyncScheduler с backoff/cancellation/revoked skip. Production auto sync=false.

Обновления используют ETag+content hash; deleted/cancelled/full-range missing events удаляются. Verify не продвигает sync tokens. Tenant/owner и Fernet encryption сохранены. `API_CONTRACT.md` содержит exact API для RC5.

Проверки: **85 backend unit + 32 PostgreSQL integration = 117**, включая lifecycle, updates/deletes, tenant isolation, concurrent sync и scheduler. Только mock calendar. MR !28 ожидает runner queue; persistence зависит от него. Следующий этап — frontend Calendar.

## 12. RC4 frontend Calendar

Реализованы typed calendar API client, `/calendar` route/navigation, day/week controls, upcoming, search/calendar filter, conflicts, workload, meeting details и optional AI fields. Отдельный `YandexCalendarIntegration` поддерживает connect/verify/selection/sync/revoke/scheduler без browser secret storage. Mail UI сохранен; E2E selectors сделаны exact для совместимости двух integrations.

Проверки: **84 Vitest**, **20 Playwright passed + 4 live skipped**, включая desktop/mobile mock calendar и существующий mail flow. Production build/ESLint/TypeScript/npm audit PASS. Local demo launcher выполняет полный сценарий.

Shared Runner quota исчерпана; MR !28/!29 и frontend MR не объединяются до успешного CI. Подготавливается self-hosted project runner с Docker executor, privileged=false и без host Docker socket в jobs. Следующий MR — AI calendar + общий Dashboard.

## 13. RC4 AI и общий Dashboard

Calendar sync использует optional analysis provider: при GigaChat disabled события импортируются без AI; при enabled новые/измененные events проходят существующий AnalysisWorkflowService и AIRequest budget. Scheduler получает analysis factory только при enabled GigaChat. Production scheduler остается disabled.

Calendar events API содержит optional score/summary/reason/action, deterministic schedule_summary и deadline_event_ids (72h keyword heuristic). Conflicts/workload не расходуют AI. Общий Dashboard получает `source_type=yandex_calendar` через существующие SourceMessage/AnalysisResult, filters работают совместно с mail.

Regression: **85 backend unit + 33 PostgreSQL integration = 118**, **85 frontend Vitest + 20 Playwright + 4 live skipped**. Повторный sync не вызывает AI; одно измененное событие — один новый анализ. Реальные API не вызывались. Финальный API для Claude notifications зафиксирован в API_CONTRACT и Issue #6.

## 14. RC4 final candidate

Локальный RC4 включает read-only CalDAV provider, persistence/selection/manual+scheduled sync, timezone/RRULE/update/delete handling, frontend day/week/upcoming/conflicts, AI new/changed analysis и общий mail/calendar Dashboard. `docs/CALENDAR_LIVE_ACCEPTANCE.md` содержит точный protocol для будущего owner-approved live run; текущий Yandex NOT TESTED.

Локальный regression: **85 backend unit + 33 PostgreSQL integration = 118**, **85 Vitest**, **20 Playwright + 4 live skipped**; итого **223 passed**. Ruff/ESLint/TypeScript/build/audit и Docker/Compose проверяются на финальном diff. Реальные API/VPS не используются.

`docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md` — актуальный handoff Claude для Telegram notifications, только план/контракт без реализации. MR !28–!32 остаются unmerged до восстановления CI. RC3 сохранен, RC4 tag не создан.

## 15. RC4+RC5 integration

`docs/RC4_RC5_INTEGRATION.md` содержит актуальный граф MR, migration graph, conflicts и результаты. Локальная integration branch объединяет RC4 final и RC5 review hardening `4f89418f72dce3a9ced46cc9a152acf1aed5939b`. Добавлена Alembic merge `20261210_0004` с двумя родителями; clean/RC3/RC4/RC5/downgrade/upgrade PASS с сохранением user/source/analysis.

Результаты: **124 backend unit + 86 PostgreSQL integration = 210**, **101 Vitest**, **26 Playwright + 4 live skipped**, всего **337 passed**. Docker/Compose/audit PASS. RC4 adapter выполняется. Добавлен стабильный read_calendar_events API и selected_only для уведомлений. #11 deadline design подготовлен в `docs/DEADLINE_EXTRACTION.md`. Merge Claude запрещен без отдельного разрешения; !42 требует merge revision в integration MR. CI quota блокирует все merges.

## 16. RC6 semantic providers, RC8 contract и RC7

`docs/architecture/RC6_SEMANTIC_MEMORY.md` фиксирует optional Qdrant payload multitenancy, PostgreSQL source of truth, managed GigaChat/local embedding options, incremental indexing/update/delete/rebuild и resource limits. TLS validation не отключается.

Ветка `feat/kimi/rc6-semantic-providers` основана на `integration/kimi/rc4-rc5@9678fe2` + architecture `67bcff1`. Draft MR **!45** опубликован на stacked integration target; implementation commit `df24b241d586d18f9f866f570e1db8952d1bee23`. Добавлены GigaChat Embeddings и Qdrant adapters, persistent cross-process budget, stable RC8 segment/item IDs, batch/dimension validation, retry/backoff, bounded concurrency, mocks и metrics. Реальные external APIs не используются. Production Qdrant, общие models/migrations/API и indexing worker отсутствуют.

`docs/architecture/RC6_RC8_INDEXING_CONTRACT.md` фиксирует source contract и migration order RC8 schema → RC6 outbox. `docs/RC8_SEMANTIC_HANDOFF.md` содержит review и следующий technical assignment для Claude. `docs/architecture/RC7_DIALOGUE_ASSISTANT.md` задает RAG citations, fresh PostgreSQL reads, prompt-injection isolation, history/context и budgets.

Полный regression на итоговом diff выполняется перед MR; точные counts в `CURRENT_STATE.md`. CI quota остается merge blocker. Новых migrations нет, single head `20261210_0004`.

## 17. RC6 search и RC7 local assistant

Ветка `feat/kimi/rc6-semantic-search` включает !45 и опубликована как stacked Draft MR **!46** на `feat/kimi/rc6-semantic-providers`; implementation commit `e2a283afb7d77970ceccfd4f18471d2a7a98d47d`. Она добавляет PostgreSQL source mappers, normalization/chunking/content hashes, on-demand indexing/reconciliation, authorized semantic search и frontend `/search`. Persistent indexing outbox не реализован; orchestration локальная и заменяемая, надежная фоновая доставка не заявляется. Все search hits повторно проверяются через PostgreSQL organization/owner/hash.

RC7 добавляет read-only RAG `/assistant/chat` и frontend `/assistant`: structured claims, fresh citations, insufficient context, prompt-injection separation, bounded context/history, separate budgets и in-memory `ConversationRepository`. Persistent history отсутствует (`history_persisted=false`). Production semantic/assistant disabled by default; mock providers production-запрещены. API согласован в Issue #14 и `API_CONTRACT.md`.

Russian benchmark — `docs/SEMANTIC_RETRIEVAL_BENCHMARK.md`: Recall@5 0.625, MRR 0.5, Precision@5 0.125, no-answer FP 1.0, isolation violations 0. Это не real semantic quality.

Финальный regression: **158 backend unit + 88 integration + 105 Vitest + 30 Playwright = 381 passed**. Static/Docker/Compose/audit PASS. CI integration job включает все integration files и Qdrant service; dedicated runner отсутствует. Новых migrations нет, single head `20261210_0004`. Следующие migrations только после согласования RC8 head: indexing outbox, persistent indexing state и conversation history.

## 18. RC6/RC7 stabilization

Ветка `feat/kimi/rc6-rc7-stabilization` содержит !46 и !32 и опубликована как stacked Draft MR **!47**; implementation commit `4e80ebcd733942a8dadf619985b55a45f3dad1b1`. Grounding guard проверяет не только citation IDs, но lexical support, даты, ответственных, counts, completion status и календарные конфликты. Он conservative и не является полной защитой от галлюцинаций/prompt injection. In-memory conversations ограничены TTL/count/messages.

`IndexingJobRepository` и worker поддерживают idempotency, lease recovery, retry/backoff и stale generations. Blocking test доказывает, что запоздавший UPSERT не восстанавливает удаленную запись. PostgreSQL outbox/history migrations не создаются до RC8 head; design — `docs/architecture/RC6_INDEXING_OUTBOX.md`.

Реальные multilingual benchmark выполнен в отдельном venv: E5 и MiniLM имеют Recall@5/MRR 1.0, но MiniLM получил no-answer FP 0.333. E5 false positives 0. Isolation violations 0. Это не production quality acceptance. Полный отчет — `docs/LOCAL_EMBEDDING_BENCHMARK.md`.

Regression: **172 backend unit + 88 integration + 105 Vitest + 30 Playwright = 395 passed**. Static/Docker/Compose/audit PASS. Отдельный RC8 CI worktree с RC8 core `d431302`: **100 media tests passed, 0 skipped** с pinned FFmpeg; real faster-whisper weights не использовались.

## 19. Self-hosted CI runner

`docs/SELF_HOSTED_RUNNER.md` и `infra/gitlab-runner/config.toml.example` описывают отдельную Ubuntu VM, project-only Docker executor, privileged=false, resource limits, PostgreSQL service и Playwright. Docker socket доступен только Runner container, не jobs; host files/SSH/production secrets не монтируются. Registration token вводится владельцем интерактивно.

CI lint/dry-run PASS. Добавлены lockfile caches, auto-cancel, rules:changes для MR/branches и полный suite для main/tags. Secret detection/E2E сохранены, ci.skip запрещен. MR не объединяются до успешного CI. Владелец регистрирует Runner по runbook. Единая CI configuration также включает Qdrant integration и FFmpeg/FFprobe для RC8 media tests.

## 20. RC6/RC8 persistence — актуальный integration handoff

Актуальные inputs: !47 `0f157c8ababdfcc1a3a655477f3b8cc999ea5f78`, !48 `e65fcd3b453328bb3cd04e843be7ddebb5257a1b`; !48 уже содержит !43 `7b9f129` и !44 `d431302`. Integration merge `be539c9` сохраняет `/search`, `/assistant`, `/meetings` и прежние routes. **MR !49 ready for manual merge в `main`** в режиме LOCAL PASS / CI BLOCKED; merge и закрытие stacked MR выполняет владелец.

`rc6_20261214_0001` следует за `rc8_20261214_0001` и создает `semantic_source_generations`, `semantic_index_jobs`, `assistant_conversations`, `assistant_messages`. Реализованы атомарные RC8 hooks, mappers, DELETE+UPSERT по recording ID, retry/backoff, lease recovery/fencing и persistent JSONB citations. Конкретный `document.source_type` используется в RAG context, поэтому action items не теряются за родительским `meeting_minutes` snapshot type. Meeting frontend links ведут на `/meetings/{recording_id}`.

Проверки на итоговом коде: **419 Linux backend + 119 Vitest + 32 Playwright = 570 passed**; integration **115/115**. 2 backend optional/intentional skips и 4 external live skips. Clean/RC3/RC4/RC5 migrations, downgrade/upgrade и data preservation PASS. Static checks, fresh Docker builds, Compose и `npm audit 0` PASS. Официальный gitleaks не нашел findings в current tree; history synthetic placeholders рассмотрены отдельно. HTTP follow-up после restart подтвердил PostgreSQL history и meeting citation; deletion smoke оставил пустой semantic search.

Важные исправления интеграционного ревью: rollback-safe hooks, полный snapshot content hash для minutes changes, общая generation recording для UPSERT/DELETE, transaction-per-operation dedicated worker без row-lock deadlock, временные provider errors → retry, Windows binary upload/pipe/resource metrics, demo budget и mock action relevance. Это узкие fixes, не переписывание Claude providers.

E5 остается optional candidate с fingerprint и без production downloads/dependency. Project Runner не зарегистрирован, pipelines `ci_quota_exceeded`; CI не считается пройденным. Следующий hardening — heartbeat renewal для длительных embedding jobs и production/live acceptance. Подробности — `CURRENT_STATE.md`, `architecture/RC6_INDEXING_OUTBOX.md`, `RC4_RC5_INTEGRATION.md` §8.

## 21. Main принят и переход к v1.0.0

16.12.2026 владелец объединил !49. Merge commit `22738cc8198135f1ff6c4a0d615e2af58ffa4e27` совпадает в GitLab и GitHub mirror; integration SHA `e6255fcacc78521a797ddf2f5c928943056af8e0` и история обоих разработчиков сохранены. Все !28–!48 являются ancestors `main`; redundant MR автоматически merged или закрыты со ссылкой на !49, ветки не удалены. Alembic head `rc6_20261214_0001`.

Новая ветка `feat/kimi/v1-product-completion` начинается от этого main. Kimi — единственный активный агент и отвечает за RC8 и все остальные модули. Сохраненная работа Claude используется как база. Приемка предыдущего этапа — 570 local tests, CI BLOCKED по quota; это не successful CI.

## 22. Как продолжить

1. Прочитать `AGENTS.md` и актуальные обязательные документы.
2. Обновить `origin/main`, проверить фактические MR/issues и не полагаться только на этот SHA.
3. Продолжать существующий код Claude/Kimi без переписывания; создавать отдельные небольшие feature-ветки.
4. Не выдавать mock-tested vertical slice за полностью пройденный live acceptance, не логировать credentials и не генерировать фиктивные ссылки.
5. Не выполнять реальные GigaChat/IMAP calls до нового явного разрешения владельца.
6. Merge только в пределах явного разрешения владельца, после self-review, отсутствия конфликтов и зеленого CI.
