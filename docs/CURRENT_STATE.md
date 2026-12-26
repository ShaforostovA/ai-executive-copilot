# Фактическое состояние проекта

## 26.12.2026 · Обновление действующего LITE

Ветка `feat/kimi/preferences-wizard`. Передача SSH `9cdea4f`, чтение Яндекса и аудит `30cfa6b`, проверка и переключение режимов `0e94362`, интерфейс `0b04e79`. [Инструкция и таблица проверок](LITE_OWNER_UPDATE.md). На сервере остаётся 8a54dbe по данным владельца. Новых Build, публикации, CI и установки не было.

## 25.12.2026 · Рабочая ветка feat/kimi/preferences-wizard

База `8a54dbe1` сохранена отдельно. Серверный код времени `f54da18`, интерфейс `2110bf0`, запуск обновления `066150c`. На Windows проверены 597 зон, отдельные шаги мастера, рабочие минуты и неделя, сохранение в PostgreSQL, мобильная и настольная PWA. [Результаты и порядок обновления](PREFERENCES_UPDATE.md). Новая версия на VPS не установлена. Для неё требуются отдельные Build и GitLab CI.

## MR !52 · историческое срабатывание Secret Detection

BUILD_VERIFIED для 4e34b0f подтверждён локально. По данным владельца pipeline 3243405206 завершился успешно, но отчёт содержал одну находку. Deploy корректно остановился. Строка 19 в backend/tests/test_local_live.py из c715ae1 содержала только маркер формата без ключевых данных. Подробности и границы исключения описаны в [HANDOFF](HANDOFF.md). Текущий кандидат требует нового отчёта и нового Build.

## LITE · MR !52 · повтор CI

У 7be8295 подтверждён локальный BUILD_VERIFIED. В benchmark.json зафиксированы 1800,24 с, 4473 запроса, 0 ошибок, p95 30,51 мс. По данным владельца SERVER_CHECK_OK пройден. Pipeline 3242794667 остановился до pytest на qdrant:6333. Исправлены имена сервисов и диагностика готовности в CI. Для нового SHA нужны отдельные зелёный pipeline, отчёт Secret Detection и повторный Build. Развёртывание не выполнялось.

## 24.12.2026 · LITE

Полный Build 2908288 остановился на таймауте после двух smoke. Новый [протокол испытаний](RESOURCE_BENCHMARK.md) сохраняет прогресс и различает короткую диагностику и приёмку. Локальный двухминутный тест пройден вне Docker. BUILD_VERIFIED ожидается, VPS без изменений.

## 24.12.2026 · LITE ещё не допущен к установке

Ветка `feat/kimi/lite-settings` в отдельном worktree .release-smoke/lite23 продолжает 148f834fa179c77323723a9cec85e25a4a1c54c1. Изменения приложения заканчиваются на 61ac696ff184b2b307c76d7c4e7915e4e1f38965. Проверка TLS вынесена в 1357f5c83322047d86ed4822b7086fc04c01a299. Точный SHA устанавливаемого комплекта выводит Status. Предыдущий проверенный архив хранится отдельно. [Реестр](MVP_REQUIREMENTS_TRACEABILITY.md) · [Инструкция](VPS_LITE_DEPLOYMENT.md).

| Статус | Проверка | Результат |
|---|---|---|
| LOCAL PASS | Python 3.13.17, Windows | 358 unit прошли, 4 пропуска. Ruff check и format, compileall, pip check. Предупреждение Starlette о переходе с httpx на httpx2 |
| LOCAL PASS | Временный PostgreSQL 16.1 | 131 integration прошёл, включая daily journey, 1 пропуск Qdrant. Чистая БД, обновление сохранённой записи, один head lite_20261223_01, пауза очередей и конкуренция |
| LOCAL PASS | pg_dump и pg_restore в отдельную БД | Синтетический зашифрованный ключ расшифрован, найдены настройки, запись AIRequest и событие аудита |
| LOCAL PASS | Production-настройки LITE, Uvicorn TLS на loopback, собранная оболочка PWA | Два владельца, secure cookies, 401/403, CSRF, readiness, пустой LIVE, restart API и PostgreSQL, сохранность сессий и мастера. Не использовались Docker и Caddy |
| LOCAL PASS | Frontend | ESLint, TypeScript/Vite, 129 Vitest. Использованы локальные зависимости при совпадающем lockfile. Чистый npm ci --offline не завершился из-за отсутствия пакета в кэше |
| MOCK PASS | Chromium | 54 общих теста. Четыре пропущенных в общем запуске пройдены в специальных окружениях — 2 мастера на пустой БД и 2 встречи с отдельным worker и имитацией STT, поиска и ИИ. Проверялись 375, 390, 768, 1024, 1366, 1440, 1920 px. Отдельная live-acceptance исключена |
| MOCK PASS | ИИ и обработка | FFmpeg разделил 51 секунду на 25 + 25 + 1, HTTP перехвачен. Подтверждение платного теста GigaChat, запрет повтора и внешних запросов без согласия. Синхронизация в сценарии нагрузки проверена отдельно на тестовых провайдерах |
| LOCAL PASS | Инфраструктура | 11 тестов изоляции сборщика, Compose config, серверный overlay, запрет семи опасных изменений, bash -n, локальная проверка шаблонов секретов |
| FAIL | Build и npm audit в песочнице | Запрет чтения контекста desktop-linux и подключения к pipe Docker. Запрос npm advisories не прошёл. Маркера успешной сборки нет |
| CI BLOCKED | GitLab | glab не авторизован в песочнице, gitlab.com:443 недоступен. Статус MR !50 и квота неизвестны. Новая ветка не отправлена. Secret Detection не подтверждён |
| NOT TESTED | Linux Python 3.13, PG17, Qdrant, образы, VPS | Нужен запуск Build вне песочницы. LOAD TEST PASS и LIVE PASS отсутствуют |

На Windows initdb вывел ошибки создания restricted token 87 и повторного запуска 3. Он завершился с кодом 0, создал новый каталог, PostgreSQL успешно стартовал дважды. Сообщения не подтверждают ограничение полномочий процесса. В Chromium присутствовало предупреждение о переменных NO_COLOR и FORCE_COLOR. Пропуски unit касаются отсутствующего espeak-ng, faster-whisper, POSIX-групп и сценария без уже установленного RC4.

### Что ещё не завершено

* Автономный удалённый сервис embeddings, согласованное резервирование ресурсов на нескольких узлах и автоматический переход профилей не реализованы. Отдельный STT-узел требует существующей инфраструктуры COMPUTE. Выбор compute в UI сам сервер не устанавливает. E5 на production остаётся запрещённым. Отдельных испытанных пакетов дополнений LITE нет.
* Состояние модулей отражает настройки, зависимости и доступные проверки. Нет полного жизненного цикла «запускается/работает/ошибка» для каждого внешнего провайдера. Состояние планировщиков и подключения workers отображаются раздельно. Долгосрочное прогнозирование нагрузки планируемых заданий, калибровка тяжёлых операций и автоматическая выгрузка по времени простоя всех моделей не завершены.
* Настройка поставщиков и лимитов требует серверных параметров. Изменение ключей в UI не заменяет настройку всех процессов. Для assistant и embeddings нужны серверные реквизиты. Платный тест в UI реализован для генерации. Для STT и embeddings отдельного платного теста нет. Единая смета всех провайдеров и нескольких узлов не подтверждена.
* Для допуска необходимы [нагрузочная проверка](RESOURCE_BENCHMARK.md), рабочий GitLab CI, проверка образов, восстановление файловых томов и настоящего Qdrant, серверная приёмка, затем отдельно согласованный внешний пилот. Внешние действия и платные запросы не выполнялись.

## [Закрытый VPS](CLOSED_VPS.md)

Развёртывание закрытого VPS заблокировано до SSH-аутентификации. Проверены только локальные Compose config, Chromium desktop/mobile с пустым LIVE, HTTPS API и обработка архива журнала. Серверные Docker, автозапуск, таймер и восстановление PG17 не проверены.

## Техническая приёмка 22.12.2026 · после a44ba51

Код 4b00d48 в существующей .release-smoke/candidate22. Добавлены журнал и оценка затрат AI, отзыв сессий при сбросе, рабочие часы и дата экспорта. 353 unit, 127 integration на временном PG16, 129 Vitest и 48 Playwright прошли. [Проверки, ограничения и запуск](LIVE_TECHNICAL_CHECK.md). Исторические результаты ниже относятся к предыдущей сборке.

## 22.12.2026 · локальный кандидат, MR !50

[Итог по десяти разделам](ACCEPTANCE_22DEC.md) обновляет результаты ниже. Срез приложения ddb0b7b в .release-smoke/candidate22. В основной папке остаётся f5d17f4 с правками. На Windows пройдены 349 unit, 126 integration на временном PG16, 129 Vitest, 48 Playwright и три конфигурации Compose. Реальная эксплуатация, Linux, PG17, актуальная проверка Qdrant, GitLab, аудит зависимостей и offline-образы остаются открытыми.

## 21.12.2026 · локальная проверка MR !50

Последний коммит f5d17f4 и незакоммиченные правки описаны в [реестре MVP](MVP_REQUIREMENTS_TRACEABILITY.md). Проверены отдельный LIVE с локальной речью, единый сценарий PostgreSQL с тестовыми провайдерами, точные переходы по цитатам, обновление адаптивной PWA и защита аудио при очистке временных каталогов. Полная внешняя приёмка остаётся открытой. Качество распознавания синтетической русской речи неудовлетворительное. Основная конфигурация и рабочие данные не менялись.

## MR !50 · проверка MVP от 18.12.2026

**LOCAL PASS / CI BLOCKED** для проверенной локальной части. Программный срез 6049e286744e921fb9acfacb6aa2053d50f031b0, ветка feat/kimi/v1-product-completion. Точный SHA с документацией и состояние нового pipeline см. в [MR !50](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/merge_requests/50). У предыдущего pipeline 3211836141 задания остановлены с ci_quota_exceeded. Внешняя приёмка и финальная offline-поставка открыты. Архивы более ранних SHA для этой версии не подходят.

- Реализованы адаптивная навигация, стабильная сетка календаря, согласование дат, состояния загрузки и ошибок, изолированный [локальный LIVE](LOCAL_LIVE.md), ручные оценки, скрытие и восстановление карточек, завершение поручений, планировщик с подтверждением, разрешаемый импорт Telegram, папки IMAP и защита бюджета. Подробности и ограничения собраны в [реестре](MVP_REQUIREMENTS_TRACEABILITY.md).
- Linux Python 3.13 с PostgreSQL 17 и Qdrant v1.20.2 — 444 passed, 2 skipped. В общем образе нет faster-whisper, реальная модель испытана отдельно. Проверка запасного пути RC5 пропущена при наличии RC4, проверен адаптер PostgreSQL. Два предупреждения об устаревших интерфейсах TestClient/httpx и verify со строковым путём к CA. Ruff, проверка формата, compileall и pip check пройдены.
- Чистая установка npm ci, TypeScript, ESLint, 125 Vitest, production build, npm audit (0 уязвимостей) и 46 Playwright desktop/mobile пройдены. npm предупредил об окончании поддержки ESLint 9.39.5. Два сценария live-acceptance.spec.ts с внешним Яндексом исключены по условиям допуска. Chromium проверил 11 экранов × 5 ширин, а также обновление PWA с 00382b9 на 6049e28 без API в кэше. Физических устройств не было.
- Проверены Docker-сборка приложения и Compose config для prod, vps-4gb, telegram, transcription, full и compute-worker. FULL запускался на закрытой сети с отдельным адресным диапазоном для приёмки. Подтверждены версия JS по HTTPS, вход, новый пустой Dashboard, загрузка, локальная модель, удаление аудио, сохранение трёх сегментов при сбое AI, одно задание индексации и рестарт API и worker. Нулевой бюджет закономерно блокировал протокол и эмбеддинги. Найденная при первом прогоне ошибка записи пустого протокола исправлена в 00382b9, повторные загрузки прошли.
- Проверены pg_dump и pg_restore в отдельную БД, откат копии до v1_20261216_0001 и upgrade до единственной вершины v1_20261217_0003. Сохранены 6 технических пользователей, 12 сегментов и 5 записей. Не переносите результаты на испытания реальных провайдеров или на ограниченный VPS.
- Открыто — визуальное решение владельца, квота CI, внешняя проверка по [порядку согласования](LOCAL_LIVE.md), качество русской речи, Android/iOS и [пилот](PILOT_MEASUREMENTS.md). Затем собрать семь образов linux/amd64, manifest и SHA-256 по точному принятому SHA. Релизный тег и развёртывание требуют отдельного решения.

---

### История до текущего среза

## MR !50 · 17.12.2026

Исправлен запуск [локального демо](LOCAL_DEMO.md) из чистой Windows PowerShell 5.1. На 039616c при занятом порте Compose читал переменные PostgreSQL до их установки. Проверены конфликт порта, повторное использование своего PostgreSQL, запуск после остановки, сохранность данных и изоляция от чужих контейнеров. Итоговый SHA и контрольные суммы поставки приведены в [MR !50](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/merge_requests/50).

## v1.0.0-rc.1 · 16.12.2026

**LOCAL PASS / CI BLOCKED**. Linux 437 passed, 2 skipped, Vitest 122, Playwright 32. Проверены PostgreSQL 17, Qdrant и mock-интеграции. GitLab job secret_detection в pipeline 3209610832 остановлен по ci_quota_exceeded. Облачный CI, внешняя приёмка и развёртывание остаются открытыми.

Ветка `feat/kimi/v1-product-completion`, база `22738cc8198135f1ff6c4a0d615e2af58ffa4e27`. Исправления приложения и профилей в `4e8753e`, проверка offline-пакета в `f4b3ebe`. Итоговый SHA берите из поля `commit` в manifest и сверяйте с HEAD итогового MR. [Протокол RC](V1_RELEASE_CANDIDATE.md) описывает проверки и ограничения.

## Исторические записи до финальной проверки RC

Дата актуализации: 16.12.2026.

## Main после принятия !49

Владелец вручную объединил MR !49. `origin/main` и GitHub mirror совпадают на merge commit `22738cc8198135f1ff6c4a0d615e2af58ffa4e27`; исходный integration HEAD `e6255fcacc78521a797ddf2f5c928943056af8e0` сохранен без squash. Все ветки !28–!48 подтверждены ancestors `main`, авторы Claude Code и Kimi/Andrey сохранены. Redundant MR автоматически отмечены merged или закрыты с комментарием и ссылкой на !49; рабочие ветки не удалены. Alembic head — `rc6_20261214_0001`.

Текущая разработка v1 ведется в `feat/kimi/v1-product-completion` от принятого `main`. Kimi — единственный активный full-stack AI-агент; Claude временно неактивен и не является блокирующей зависимостью. Следующий этап — фактический функциональный аудит, устранение пользовательских пробелов, reliability hardening, полная приемка и offline release candidate. Статус предыдущей приемки — **570 локальных проверок passed / CI BLOCKED**, не successful cloud CI.

В текущем кандидате добавлены owner-scoped список/восстановление/удаление AI-диалогов, heartbeat renewal semantic jobs, transactional semantic outbox для mail/calendar в дополнение к RC8, явные сроки писем (`deadline_at`, точная цитата и timezone) с migration `rc7_20261216_0001`, напоминания `EMAIL_DEADLINE` за 24/2 часа и приватное `MEETING_READY`. Dashboard читает настоящие RC8 action items через owner-scoped API. Локальный launcher поддерживает `-PostgresPort` для занятого порта. Browser acceptance на полном mock/demo stack: **32 Playwright passed, 4 external live skipped**, включая RC8 upload→worker→minutes→semantic search→ответ об ответственном с citation→delete и assistant restore/delete.

Semantic worker получил per-claim lease tokens, fencing поздних finish и safe recovery без ложного SUCCEEDED. Новый Alembic head — `v1_20261216_0001`. Десять повторных серий на изолированной PostgreSQL дали **90/90 concurrency tests** для semantic/transcription/notification workers. Demo startup reconciliation автоматически восстанавливает in-memory index из PostgreSQL и удаляет orphans без повторных embedding calls для unchanged hashes; для внешних providers автоматический startup backfill запрещен. Полный restart через launcher подтвержден в браузере: без ручной индексации AI отвечает `Ответственный: Анна.` с правильной meeting citation. Production GigaChat minutes подключен к transcription worker с owner budget, bounded map-reduce и lifecycle cleanup; live GigaChat не вызывался. Реальный local faster-whisper-small на synthetic Russian TTS: **2/2 runs ok**, RTF 0.1406, peak RSS 545 MiB, WER 0.68/CER 0.2216 — adapter работает, качество TTS ограничено. Реальный E5 extended benchmark: Recall@5/MRR 1.0, no-answer FP 0, isolation violations 0 на calibration/evaluation, peak RSS ~1.20 GiB. Это не production-quality/live acceptance. Исправлена маркировка DEMO/LIVE: DEMO источник теперь сохраняет DEMO в owner-scoped API response даже при structured analysis; production guard не ослаблен. Добавлены minimal/full/separate-compute profiles, optional local STT image и Qdrant-aware readiness. Fresh production images прошли internal-CA HTTPS/auth/security/backup/restore/Fernet smoke; full mock orchestration и worker restart также прошли без published DB/Qdrant ports. Оценка 4 vCPU/8 GiB остается предварительной. Реальные внешние API не вызывались. Эти изменения еще не являются финальным release acceptance.

## Исторический integration candidate до merge

Текущая ветка — `integration/kimi/rc6-rc8`, **MR !49 ready for manual merge в `main`**, режим приемки **LOCAL PASS / CI BLOCKED**. Она содержит !47 `0f157c8ababdfcc1a3a655477f3b8cc999ea5f78`, RC8 persistence !48 `e65fcd3b453328bb3cd04e843be7ddebb5257a1b` (включая !43/!44) и merge conflict resolution `be539c9` без изменения рабочих веток Claude. Все source branches !28–!48 подтверждены ancestors кандидата. `origin/main` также ancestor, дополнительный merge с main не требуется.

Реализованы RC8 semantic mappers для transcript/minutes/decision/action, stable segment/item IDs и timecodes; transactional PostgreSQL outbox с generations, SKIP LOCKED, retry/backoff, lease recovery/fencing и deletion compensation; PostgreSQL conversation history с owner isolation, TTL/retention и JSONB citations. RC8 hooks используют исходную RC8 transaction; rejected items не индексируются, mock transcripts сохраняют DEMO metadata. Qdrant не является источником полномочий.

`multilingual-e5-small` — предварительный optional candidate, не production dependency. Model/revision/dimension/index schema входят в fingerprint; несовместимые embeddings не смешиваются, downloads production-запрещены. GigaChat Embeddings сохранен как альтернатива. Synthetic benchmark не является production quality acceptance.

Единый Alembic graph: `20261210_0004 → rc8_20261214_0001 → rc6_20261214_0001`. Clean/RC3/RC4/RC5 upgrades, downgrade/upgrade и сохранение users/source messages/analysis results проверены на одноразовых PostgreSQL 17 databases. Опубликованные RC4/RC5/RC8 migrations не изменялись.

Regression на итоговом коде: **419 Linux backend tests passed**, **119 Vitest passed**, **32 Playwright desktop/mobile passed**, всего **570 passed**. Integration suite отдельно — **115/115**. Backend имеет 2 optional/intentional skips; 4 external live E2E не запускались. Ruff/format/compileall/pip check, ESLint/TypeScript/build, fresh Docker builds, Compose validation и `npm audit 0` — PASS. Официальный secrets analyzer/gitleaks не нашел findings в current tree; 7 history findings проверены как synthetic placeholders. HTTP RC8→outbox→search→AI citation и follow-up после restart подтверждены на synthetic meeting; DELETE jobs оставляют пустой search.

Локальный demo launcher запускает PostgreSQL, mock mail/calendar/GigaChat, semantic worker, Telegram mock и transcription worker. Он не вызывает внешние API и не скачивает E5. В старом local-demo volume обнаружен и исправлен schema drift отсутствующей RC5 `meeting_lead_minutes` по опубликованному DDL; чистые migrations этой проблемы не имеют.

Dedicated project runner по-прежнему не зарегистрирован; последние pipelines завершились `ci_quota_exceeded` до test jobs. Владелец временно разрешил merge по локальным результатам без обязательного успешного облачного CI; это не объявляется successful CI. Исполнимый merge graph без duplicate !43/!44/!48 — `docs/RC4_RC5_INTEGRATION.md` §8. Единая инструкция владельцу — `docs/SELF_HOSTED_RUNNER.md`.

Оставшиеся hardening/acceptance задачи: автоматическое heartbeat продление длительных embedding jobs, расширенный held-out benchmark, production Qdrant/resource review и live GigaChat/Yandex/Telegram/STT acceptance. Grounding guard остается conservative heuristic, а не полной защитой от галлюцинаций/prompt injection.

## Исторический snapshot 14.12.2026

База текущей RC6/RC7 ветки: `integration/kimi/rc4-rc5@9678fe26d90722f24931f6dff1053dcdf6c15768`, RC6/RC7 candidate и `feat/kimi/self-hosted-runner`. Shared Runner quota исчерпана, project runner не зарегистрирован; MR не объединяются до успешного обязательного CI.

Подготовлены project-only Ubuntu 24.04 Docker Runner config, `docs/SELF_HOSTED_RUNNER.md` и единая CI configuration с caching/auto-cancel/rules:changes, Qdrant и FFmpeg. Main/tags сохраняют полный regression; no ci.skip. Token не запрашивался, VPS не изменялся.

Опубликован Draft MR **!45** `feat/kimi/rc6-semantic-providers` → `integration/kimi/rc4-rc5`; implementation commit `df24b241d586d18f9f866f570e1db8952d1bee23`. MR pipeline `3194333180` и push pipeline `3194331347` завершились до запуска jobs с `ci_quota_exceeded`; это не test failure. Merge запрещен до green CI и retarget на актуальный main после RC4+RC5.

Опубликован stacked Draft MR **!46** `feat/kimi/rc6-semantic-search` → `feat/kimi/rc6-semantic-providers`; implementation commit `e2a283afb7d77970ceccfd4f18471d2a7a98d47d`. Он добавляет RC6 search и RC7 local assistant поверх !45. Merge и retarget выполняются только после зависимостей и успешного обязательного CI.

Опубликован stacked Draft MR **!47** `feat/kimi/rc6-rc7-stabilization` → `feat/kimi/rc6-semantic-search`; implementation commit `4e80ebcd733942a8dadf619985b55a45f3dad1b1`. Он добавляет grounding/retention, indexing preparation, реальные local model benchmarks и единую CI configuration с !32. Merge ожидает dependencies и green CI.

Обновленная `integration/kimi/rc4-rc5` содержит RC4 final и RC5 review hardening `4f89418f72dce3a9ced46cc9a152acf1aed5939b`, merge revision `20261210_0004` с родителями `20261210_0003` и `rc5_20261210_0002`, а **337 local tests passed**. Граф — `docs/RC4_RC5_INTEGRATION.md`. !42 нельзя объединять без merge revision.

**Локальный RC4 candidate собран:** read-only Yandex CalDAV, selected calendars, PostgreSQL sync/scheduler, timezones/RRULE/deletions, calendar day/week UI, conflicts/workload/deadlines, AI new/changed analysis и общий mail/calendar Dashboard. Local demo launcher подтверждает end-to-end без внешних API. Полный локальный suite: **118 backend + 85 frontend unit + 20 Playwright passed + 4 live skipped = 223 passed**.

`docs/CALENDAR_LIVE_ACCEPTANCE.md` задает live protocol, статус реального Yandex — NOT TESTED. `docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md` передает Claude фактический notification payload без реализации RC5. RC3 tag/artifacts не изменяются, RC4 tag не создается, VPS не изменяется.

Frontend Calendar реализован и локально проверен: **84 Vitest + 20 Playwright passed + 4 live skipped**. Local demo сценарий работает на desktop/mobile без внешних API.

База RC6/RC7 stabilization: проверенный RC4+RC5 integration `9678fe2`, architecture !34, providers !45, search/assistant !46 и CI !32. Текущая ветка — `feat/kimi/rc6-rc7-stabilization`; `main` остается `7cfb7826a17631f8d04a9848702295e4a173b688` до разблокировки CI и последовательного merge.

VPS deployment отложен и не блокирует локальную RC4/RC5/RC6/RC7 разработку. RC3 tag/artifacts сохраняются без изменений. Kimi ведет integration/RC6/RC7/CI; Claude ведет RC8 transcription и ранее реализованный RC5 Telegram scope.

RC6 теперь включает PostgreSQL mappers для mail/calendar, Unicode normalization, deterministic chunks/content hashes, safe source loading, on-demand incremental/rebuild, orphan reconciliation и authorized `/semantic/index` + `/semantic/search`. Все hits повторно проверяются через PostgreSQL organization/owner/hash. Persistent indexing outbox отсутствует; фоновая надежная доставка не заявляется. Frontend `/search` предоставляет явные index commands, filters и fresh source links.

RC7 реализован как локальный read-only RAG candidate: bounded retrieval/context/history, structured claims, citation validation, insufficient context, separate embedding/completion budgets, `ConversationRepository` и in-memory implementation. Frontend `/assistant` поддерживает suggested/follow-up questions, generation/error states и citations. `history_persisted=false`; persistent history и внешние actions отсутствуют. Production semantic/assistant defaults disabled, mock providers production-запрещены.

RC6/RC8 contract и handoff: `docs/architecture/RC6_RC8_INDEXING_CONTRACT.md`, `docs/RC8_SEMANTIC_HANDOFF.md`. RC7 implementation/security design: `docs/architecture/RC7_DIALOGUE_ASSISTANT.md`. API зафиксирован в `docs/API_CONTRACT.md` и Issue #14. RC8 tests Kimi не повторял.

Stabilization добавляет conservative grounded-claims guard: lexical support, dates/deadlines, assignee, counts, completion status и deterministic calendar conflicts. Это не полная защита от галлюцинаций/prompt injection. In-memory conversations получили TTL/max conversations/max messages. Добавлены `IndexingJobRepository` и worker с idempotency, lease recovery, retry/backoff и stale-generation protection против восстановления удаленных vectors; PostgreSQL migrations пока нет. Подробности — `docs/architecture/RC6_INDEXING_OUTBOX.md` и `docs/architecture/RC7_DIALOGUE_ASSISTANT.md`.

Russian synthetic benchmark: Recall@5 `0.625`, MRR `0.500`, Precision@5 `0.125`, no-answer false positives `1.0`, isolation violations `0`. Это deterministic mock pipeline, не оценка реальной semantic quality; thresholds 0.5+ снижают false positives, но сильно ухудшают recall. Подробности — `docs/SEMANTIC_RETRIEVAL_BENCHMARK.md`.

Реальные локальные модели проверены на отдельных calibration/evaluation fixtures. `multilingual-e5-small`: Recall@5/MRR `1.0`, no-answer FP `0`, peak RSS ~1.16 GiB. `paraphrase-multilingual-MiniLM-L12-v2`: Recall@5/MRR `1.0`, no-answer FP `0.333`, peak RSS ~1.12 GiB. Thresholds выбраны только на calibration; isolation violations `0`. Результаты не являются production quality acceptance. См. `docs/LOCAL_EMBEDDING_BENCHMARK.md`.

Финальный локальный regression: **172 backend unit + 88 integration (PostgreSQL/Qdrant) + 105 Vitest + 30 Playwright = 395 passed**; 1 intentional backend duplicate skip и 4 opt-in live skips. Ruff, format, compileall, pip check, ESLint, TypeScript, production build, Docker builds, dev/prod+VPS+Telegram Compose и `npm audit` (0 vulnerabilities) — PASS. CI integration job запускает все integration files, PostgreSQL 17 и disposable Qdrant; backend tests получают pinned FFmpeg `7:7.1.6-0+deb13u1` на Debian 13. Отдельный RC8 CI worktree: **100 media tests passed, 0 skipped**, mock provider, без real faster-whisper weights. Dedicated runner еще не зарегистрирован. Новых Alembic revisions нет, head `20261210_0004`.

Предыдущие аудиты Phase 0 и team bootstrap сохранены в Git history. История реализации — `docs/PHASE1_BACKBONE.md` … `docs/PHASE5_PUBLIC_MVP.md`, release runbook и MR !1–!24.

## 1. Краткий вывод

В `main` объединены offline deployment, командная документация, надежная ручная Yandex sync, frontend подключения интеграций, Dashboard filters, bounded automatic sync и MVP handoff.

**Vertical slice подтвержден и mock-тестами, и локальными live-шагами:** login → Yandex connect → independent IMAP verify → sync двух synthetic писем → GigaChat structured analysis → PostgreSQL → Dashboard/source/search/filters → repeat без дублей → budget 429 на третьем письме → revoke. Production VPS не изменялся, automatic sync оставалась выключенной.

**Исторический процессный FAIL сохраняется:** во время отладки выполнялись повторные sync, а записи `AIRequest` очищались. Фактически реальных GigaChat completions было **больше разрешенных трех**; точное число восстановить нельзя. Владелец принял функциональную работоспособность почтового MVP для подготовки RC3, но не принял нарушение лимита как PASS.

MR !24 добавил независимый opt-in live acceptance completion limit на уровне HTTP: persistent JSON counter, cross-process file lock, atomic writes и fail-closed errors. Standalone smoke и backend используют общий счетчик; production настройки запрещают этот режим.

Текущая RC3 ветка добавляет GigaChat-specific Linux CA bundle, offline build/manifest/checksums и RC2→RC3 upgrade/rollback plan. Реальные API повторно не вызывались; release tag и deployment не выполняются.

MR !22 исправляет Unicode output smoke и безопасную обработку wrapped IMAP errors, добавляет regression/live E2E и фиксирует фактические результаты. Публичный API не изменен. MR и main pipelines успешны, GitHub mirror автоматически синхронизирован.

## 2. Git и Merge Requests

MR !1–!24 объединены. Новый релиз/tag после `v0.1.0-rc2` не создавался; release commit тега остается `59ea315`.

| MR | Результат | Merge commit | Финальный pipeline |
|---|---|---|---|
| !10 — offline staging deployment | merged | `6890385019ec886e4da3154e42e794de8ed52043` | [#3120419371](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3120419371) — success |
| !11 — team bootstrap | merged после обычного merge с !10 | `16e6d23bdd50535f351437ca76c1077b01369b46` | [#3164394662](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164394662) — success |
| !12 — Yandex sync reliability | merged после дополнительного review | `9a949d2cd6d9cdc0f493647e4b9866a011238a40` | [#3164483133](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164483133) — success |
| !13 — Yandex integration UI | merged параллельным frontend-разработчиком | `4e17efbde0a5f027d848a4e12e32928c520d9858` | [#3164469339](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164469339) — success |
| !14 — frontend audit dependencies | merged | `a1e70f6f124861bd70919e1145729d361f32953e` | [#3164467757](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3164467757) — success |
| !15 — vertical slice handoff | merged | `67bfb336afa529207c0abbc4b477c67dbc44f580` | [#3167920739](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3167920739) — success |
| !16 — integration lifecycle | merged после разрешения HANDOFF conflict и review | `72504b3c373f401e821a066a2f65bd9fb6453fdc` | [#3173222581](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173222581) — success |
| !17 — independent verification UI | merged | `1cc4d75c781de424cc9b4bdb73ef4c36c6d71001` | [#3173617447](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173617447) — success |
| !18 — Dashboard attention filters | merged | `72a7139295bd78703bab527d508997ed56851aec` | [#3173704763](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173704763) — success |
| !19 — live acceptance protocol | merged | `f17afd3e1ff0f990b7e82703b2efc0b988a5f691` | [#3173800142](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3173800142) — success |
| !20 — bounded automatic sync | merged | `b2a7358365f2b006e5fd5c8428081b4e0db26a1b` | [#3174548178](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3174548178) — success |
| !21 — MVP candidate handoff | merged | `a970aa0eb69a51582256cb36d5b73e0e039cbf40` | [#3174598298](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3174598298) — success |
| !22 — live acceptance regressions | merged | `42565c1c67c56ebb1be84215bd94d634dcdaa433` | [#3175214219](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3175214219) и [#3175233921](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3175233921) — success |
| !23 — final live acceptance docs | merged | `b0c14ebd3043aed82ede6cc6abd786fe183ed875` | [#3175289524](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3175289524) — success |
| !24 — persistent live completion limit | merged | `c95c5f16c8f58311ca35bc801fa03604261e152e` | [#3176595884](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/pipelines/3176595884) — success |

Force push и прямой push в `main`/GitHub не использовались. Live acceptance выполнялся только локально с отдельной PostgreSQL и technical mailbox; VPS не изменялся.

## 3. Готовность по функциям

| Функция | Фактическое состояние | Доказательство / ограничение |
|---|---|---|
| FastAPI / security / typed errors | Реализовано | Request IDs, CORS/CSRF, rate limits, `/healthz`, `/readyz`; wrapped IMAP errors получают безопасные 502/503 |
| PostgreSQL 17 / SQLAlchemy / Alembic | Реализовано | 27 integration tests; downgrade base + upgrade head |
| Server auth и tenant/owner isolation | Реализовано | Integration + browser tests; server session hash и owner filters |
| React / TypeScript / Vite / PWA | Реализовано | 78 unit tests, production build, responsive UI |
| Dashboard | **Live confirmed локально** | Два разных приоритета, summary/reason/action, source/importance filters, search, source detail |
| Yandex integration UI | **Live confirmed локально** | Connect/verify/sync/revoke, `credentials_configured`, lifecycle/error states, Dashboard refresh |
| Ручная Yandex sync API | **Live confirmed локально** | Два synthetic письма, repeat без дублей, cursor и budget block; transient IMAP timeout обработан regression fix |
| GigaChat OAuth/provider | **Live confirmed** | OAuth, TLS с доверенными Windows root CA, structured output и Pydantic validation; русский stdout исправлен |
| Yandex IMAP adapter | **Live confirmed** | TLS, read-only SELECT/verification, UID cursor и реальная sync technical mailbox |
| Автоматическая Yandex sync | Реализована и mock-tested, **production default disabled** | Bounded scheduler, interval/backoff/concurrency; live/production не проверялась |
| Открытие исходного письма | **Частично** | Internal source detail live подтвержден; Yandex `source_url=null`, фиктивная ссылка не создается |
| AI usage budget | Реализовано, штатный live case PASS; процессный лимит FAIL | Verify не создает AIRequest; repeat не списывает; третье новое письмо → 429 до provider. Общий лимит acceptance был превышен при отладке |
| Offline deployment | Реализовано в `main` | `docs/OFFLINE_DEPLOYMENT.md`, `infra/scripts/offline_load.sh`; VPS здесь не менялся |
| Frontend dependencies | Исправлено | `npm audit` — 0 vulnerabilities |
| Calendar / Telegram / Qdrant / AI chat / стенографист | Не реализованы | Последующие этапы после Yandex MVP |

## 4. Надежность ручной синхронизации !12

- `GigaChatError`/`AnalysisWorkflowError` → `503 Analysis provider could not produce a validated result.`; GigaChat rate limit и AI budget → `429`; IMAP auth/network semantics сохранена.
- Cursor сохраняется после каждого успешно обработанного сообщения в UID-порядке. При IMAP/provider/budget/save failure он остается на последнем успешном UID.
- Повтор после частичного batch не создает дубликаты и не теряет сообщения; idempotent replay не вызывает provider.
- Concurrent sync одного organization/owner сериализуется PostgreSQL advisory transaction lock на отдельном connection.
- Ожидание lock использует `pg_try_advisory_xact_lock` с короткими retry, поэтому waiting request не удерживает connection между попытками. Tests с `pool_size=2` и cancellation подтверждают освобождение lock/connection и отсутствие deadlock.
- AI calls имеют **at-least-once semantics**. Если provider ответ получен, но analysis не сохранился, cursor не продвигается, retry вызывает provider снова и каждая фактическая попытка списывает один budget item. PostgreSQL transaction не обеспечивает exactly-once внешнего paid API.
- Публичные endpoints и request/response shapes не изменены; `docs/API_CONTRACT.md` соответствует фактическим HTTP-кодам.

## 5. Проверка RC3 preparation ветки

Среда: Windows, Python 3.13.17 venv, Node.js 24.12.0/npm 11.7.0, Docker Engine 29.10.1 linux/amd64. CI/Docker baseline — Python 3.13 и Node 22.

| Проверка | Результат |
|---|---|
| Backend compileall, Ruff check/format, `pip check` | PASS |
| Backend unit | **77 passed** |
| PostgreSQL 17 integration | **28 passed** |
| **Backend всего** | **105 passed** |
| Frontend ESLint / TypeScript | PASS |
| Frontend Vitest | **78 passed** |
| Playwright desktop/mobile | **18 passed, 4 skipped**: 18 mock/local-backend tests; live tests пропущены без `.env.live-acceptance` |
| Vite/PWA production build | PASS, 6 precache entries |
| Backend и frontend Docker builds | PASS |
| Dev и production+VPS Compose config | PASS |
| `npm audit` | **0 vulnerabilities** |
| `git diff --check` | PASS |

Первый объединенный desktop/mobile прогноз получил ожидаемый login `429` на шестом входе за минуту. Повторный прогон на изолированном mock-server использовал test-only `COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS=100`; production default 5 не изменен.

Одноразовые PostgreSQL containers и API остановлены/удалены. Live env, публичный CA bundle и Playwright artifacts удалены. Secrets в проверенных backend logs не найдены. Сохраняется известный некритичный Starlette TestClient deprecation warning. MR pipeline `3175214219` и merged main pipeline `3175233921` успешны; main включает secret detection.

## 6. Внешний staging

Read-only проверка 07.12.2026 подтвердила React login, `/healthz status=ok` и `/readyz database=ok` на `https://mariandr.ru`.

Последующие merges **не разворачивались** в рамках этой работы. Нельзя считать текущий `main` автоматически развернутым на VPS. Production credentials, локальный Caddy override и состояние контейнеров не запрашивались и не изменялись.

## 7. Оставшиеся задачи и блокеры

- GitLab #1–#5 закрыты реализацией !16–!20. Yandex deep link не найден: `source_url=null`, фиктивные ссылки запрещены.
- Владельцу необходимо отозвать test app password в Yandex ID. Локальные credentials уже удалены, integration revoked, ciphertext удален.
- Исторический процессный FAIL сохранен. Независимый live limiter добавлен и mock-tested; повторный controlled live run требует нового разрешения и новый counter path. Очищать `AIRequest`/counter или повторять completion вслепую запрещено.
- Scheduler остается выключенным. Production scheduler и deployment не проверялись.
- MR !24 объединен. Следующий шаг — merge RC3 preparation после CI, сборка offline artifacts из итогового main и отдельное разрешение владельца на release tag/deployment. Production scheduler остается выключенным.
