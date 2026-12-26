# Development Roadmap

## 26.12.2026 · Сопровождение установленного LITE

Реализованы повторное скачивание снимка, проверка восстановления, раздельная активация чтения Яндекса, персональное согласие на расписание, центр интеграций, фильтры журнала и обратное переключение. Дальнейшие проверки перечислены в [LITE_OWNER_UPDATE.md](LITE_OWNER_UPDATE.md). Ресурсный профиль с дополнительным шлюзом требует собственных измерений.

## 25.12.2026 · Личное время

Реализованы выбор IANA, график с минутами и днями, раздельный мастер и сценарий обновления LITE с откатом. Следующий этап описан в [PREFERENCES_UPDATE.md](PREFERENCES_UPDATE.md). Нужны проверка Docker Desktop, CI точного SHA, проверка обновления и обратного переключения на закрытом стенде.

## MR !52 · допуск после проверки исторической находки

Исправление alias Qdrant подтверждено владельцем. Для нового SHA после замены тестового маркера требуется подтвердить пустой список находок GitLab и повторить полную проверку поставки. Сохранять артефакты 4e34b0f отдельно.

## LITE · CI перед установкой

Сохранить проверенный архив 7be8295. Для исправления readiness требуется новый pipeline MR !52 со всеми интеграционными тестами и чистым отчётом Secret Detection. Перепроверить поставку на новом SHA. Старый pipeline 3242794667 использует прежний YAML.

## 24.12.2026 · Проверка LITE

Добавлены потоковая диагностика и контроль остановки нагрузки. Открыта [приёмка Docker](RESOURCE_BENCHMARK.md) на пяти сессиях в течение 30 минут. Короткий тест приёмку не закрывает.

## 24.12.2026 · Ветка feat/kimi/lite-settings

Реализованы управление доступом, мастер, политика модулей, контроль тяжёлого слота, STT-адаптер, отдельная упаковка LITE и проверка восстановления. [Оставшаяся работа](CURRENT_STATE.md) включает испытание полного стека, CI, отдельный compute, проверку метрик worker, подготовку внешнего пилота и измерение качества на естественной речи.

## [Закрытый VPS](CLOSED_VPS.md)

- [x] Закрытая конфигурация, таймер и изолированная проверка восстановления подготовлены.
- [ ] Сверить CODEX_VPS.txt, получить доступ к серверу и Docker, выполнить диагностику, приёмку поставки и серверные проверки.

## 22.12.2026 · после первого кандидата

- [x] Журнал попыток AI, отчёт с тарифами и проверка владельцев, исправления сброса пароля, экспорта и рабочих часов.
- [x] Повторная регрессия Windows и восстановление тестовых реквизитов и журнала.
- [ ] Согласовать метаданные основной ветки, проверить MR и CI, Docker Linux/amd64, PG17, Qdrant и полное восстановление.
- [ ] Внешняя приёмка и естественная речь только по [порядку владельца](LIVE_TECHNICAL_CHECK.md).

## 22.12.2026 · актуальная очередь

- [x] Сверить резервный патч и сохранить историю. Проверить контекст цитат, диагностику лимитов, CA, управление распознаванием и [методику речи](RU_SPEECH_ACCEPTANCE.md).
- [x] Проверить новое состояние на Windows, восстановить PG16, аудио и журнал, проверить изоляцию двух HTTPS API, браузеры и локальную PWA. [Подробности](ACCEPTANCE_22DEC.md).
- [ ] Docker Engine, Linux 3.13, PG17, реальный Qdrant с восстановлением, два полных HTTPS-стенда, сборка и проверка offline-пакета.
- [ ] Авторизация GitLab, актуальная история, Secret Detection, npm audit, push и обновление !50 после проверок.
- [ ] Внешняя приёмка по [единому перечню](OWNER_ACTIVATION.md), естественная речь, мобильные устройства, пилот и университетские материалы.

## MR !50 · 21.12.2026

Выполнены локальный режим LOCAL_SPEECH, проверка E5 и восстановления индекса на отдельном Qdrant, сквозной тест с PostgreSQL и переходы по цитатам. Для мобильного клиента согласована адаптивная PWA. Оптимизация под конкретную GPU исключена. Следующие этапы — перепроверить рабочее дерево после восстановления доступа к Docker, провести [внешнюю приёмку](LOCAL_LIVE.md) с русской речью и техническими аккаунтами, проверить физические устройства, заполнить [результаты пилота](PILOT_MEASUREMENTS.md). После визуальной приёмки нужна новая offline-сборка. Источник статуса — [реестр](MVP_REQUIREMENTS_TRACEABILITY.md).

## MR !50 · 18.12.2026

- [x] 9a5f002 и последующие исправления — UX, календарь и уведомления, асинхронные состояния и пять ширин.
- [x] 50bdd00 — запуск LIVE без DEMO, отдельная конфигурация и тома.
- [x] 70149a4, 08e1a6a, 27ad8a5 и 3f9066e — приоритеты, поручения, планировщик, Telegram, IMAP, бюджет и пересоставление.
- [x] ebc2c20, 00382b9 и исправления по 6049e28 — worker, сохранение расшифровки при недоступном AI, независимость блоков, локальная регрессия и [реестр](MVP_REQUIREMENTS_TRACEABILITY.md).
- [ ] Подтвердить внешний маршрут с техническими аккаунтами по [протоколу](LOCAL_LIVE.md), оценить русскую речь и реальные мобильные устройства.
- [ ] После визуальной приёмки подготовить offline на согласованном SHA. Восстановить квоту CI, проверить pipeline без исключения обязательных заданий.
- [ ] Получить недостающие доказательства С1–С3 и [замеры](PILOT_MEASUREMENTS.md) от пяти руководителей.

### История

## MR !50 · 17.12.2026

Исправление запуска демо и целевая проверка Windows завершены в рамках существующего MR. Полная регрессия приложения относится к 039616c. Код приложения и схема БД с тех пор не менялись.

## v1.0.0-rc.1 · 16.12.2026

Локальная приёмка кода завершена. Ветка `feat/kimi/v1-product-completion`, база `22738cc8198135f1ff6c4a0d615e2af58ffa4e27`. Исправления приложения и профилей в `4e8753e`, проверка offline-пакета в `f4b3ebe`. Итоговый SHA берите из поля `commit` в manifest и сверяйте с HEAD итогового MR. [Протокол RC](V1_RELEASE_CANDIDATE.md) описывает проверки и ограничения.

До v1.0.0 остаются GitLab CI, проверка интеграций с разрешёнными аккаунтами, оценка речи и поиска на согласованном корпусе, нагрузочная проверка выбранного узла, решение владельца о выпуске.

## Исторические записи до финальной проверки RC

Актуализировано: 16.12.2026. Kimi — единственный активный full-stack агент; Claude временно неактивен, его история сохранена. Текущая цель — завершение v1 в `feat/kimi/v1-product-completion`; фактический прогресс и оставшиеся этапы фиксируются в `CURRENT_STATE.md` и `HANDOFF.md`. Ниже сохранен исторический roadmap.

## 1. Завершенная база

- MR !1–!9: FastAPI, GigaChat provider, PostgreSQL/auth, React workflow, public MVP safeguards и release/VPS preparation.
- MR !10: offline deployment.
- MR !11: общий bootstrap и API contract.
- MR !12: надежная ручная Yandex sync — cursor, idempotency, advisory lock, cancellation/pool/save failure tests.
- MR !13–!14: frontend Yandex integration UI и чистый dependency audit.
- MR !15: актуальное состояние vertical slice.
- MR !16: integration lifecycle — `credentials_configured`, independent IMAP verify, reconnect/revoke, error states и lifecycle locking.

Повторно реализовывать эти задачи не требуется. Mock-tested ручной сценарий не считается live acceptance.

## 2. Этап A — frontend verification (реализовано в `feat/kimi/yandex-verify-ui`)

Отдельный frontend MR:

- typed `credentials_configured` и `POST /api/v1/integrations/yandex/verify`;
- кнопка «Проверить подключение» без GigaChat/AI budget;
- различение revoked/unverified/connected/degraded/error без парсинга `detail`;
- последняя успешная sync, reconnect/replace/revoke, ошибки 429/502/503;
- сохранение Claude UI и добавление unit + desktop/mobile Playwright.

Критерий: local backend + PostgreSQL + mock IMAP/GigaChat воспроизводят login → connect → verify → sync → Dashboard.

## 3. Этап B — Dashboard (реализовано в `feat/kimi/dashboard-attention-view`)

Отдельный full-stack MR при необходимости:

- согласовать и реализовать #4: additive source type/title в `AttentionItem` через существующий SQL join, без N+1;
- группировка по приоритету, фильтры важности/источника и поиск по доступным событиям;
- summary, importance reason, next step, internal source и безопасная external link только при реальном HTTPS URL;
- loading/error/empty states, responsive navigation, unit + Playwright;
- backward-compatible API без фиктивных данных или неработающих controls.

## 4. Этап C — live acceptance preparation (реализовано в `feat/kimi/live-acceptance-runbook`)

Отдельный documentation MR `docs/LIVE_ACCEPTANCE_TESTING.md`:

- preconditions, отдельные technical accounts/secrets только через защищенный env;
- TLS verification, GigaChat OAuth и structured output compatibility;
- один synthetic paid completion только после разрешения;
- read-only IMAP verification, sync artificial messages, AI/PostgreSQL/Dashboard, repeat idempotency, budget и revoke;
- точные команды, ожидаемые результаты, диагностика и откат доступа.

Реальные API не вызывать до отдельного разрешения владельца.

## 5. Этап D — automatic Yandex sync (реализовано в `feat/kimi/yandex-auto-sync`)

Сначала зафиксировать architecture decision в GitLab Issue и `docs/architecture/`.

Предпочтительный минимум без Redis/Celery:

- bounded async scheduler в FastAPI lifespan, default disabled;
- настраиваемые interval/batch/concurrency, малое fixed resource budget для VPS 2 vCPU/3.8 GiB;
- общий per-owner advisory lock для manual/auto и нескольких backend instances;
- bounded retry/backoff без неограниченных paid calls, cursor/AI budget/idempotency из !12;
- revoked skip, restart recovery по PostgreSQL state, graceful cancellation;
- безопасный scheduler status для frontend через additive read-only API;
- unit/PostgreSQL/multi-instance/cancellation tests и frontend status tests.

Production auto sync остается выключенной до успешного live acceptance.

## 6. Этап E — RC3 preparation (live functional PASS, исторический процессный FAIL)

09.12.2026 локально подтверждены GigaChat OAuth/TLS/structured output, real IMAP verify, два synthetic письма, PostgreSQL/Dashboard, repeat без дублей, budget 429 и revoke. Однако повторные sync при отладке и очистка `AIRequest` привели к фактическому превышению общего лимита трех completions; точное число неизвестно. Это отдельный процессный FAIL, а не успешный acceptance.

Текущая regression/documentation ветка исправляет Unicode smoke output и wrapped IMAP error handling. Получены **90 backend + 78 frontend unit**, **18 Playwright passed + 4 live skipped**, Docker/Compose/audit PASS. Подробности и границы проверки — `docs/LIVE_ACCEPTANCE_TESTING.md`.

MR !24 устраняет техническую причину повторного превышения: opt-in persistent counter на уровне completion HTTP, общий для standalone/application, с cross-process locking и fail-closed behavior. Получены **75 backend unit + 28 PostgreSQL integration = 103 passed**, включая parallel processes, 401 retry, HTTP 503, corruption/restart и `TRUNCATE ai_requests`. Реальные API не вызывались; исторический FAIL не переклассифицируется.

Ветка `feat/kimi/rc3-release-preparation` добавляет GigaChat-specific Linux CA bundle, reproducible offline build/manifest/checksums и RC2→RC3 upgrade/rollback runbook. Полный audit: **77 backend unit + 28 integration = 105**, **78 frontend unit**, **18 Playwright + 4 live skipped**, Docker TLS trust/image checks PASS. Release tag/deployment не выполняются.

До выпуска RC3:

- завершить audit и offline release artifacts без release tag/deployment;
- MR !22 с regression fixes и документацией объединен: `42565c1c67c56ebb1be84215bd94d634dcdaa433`; MR pipeline `3175214219` и main pipeline `3175233921` успешны;
- GitHub mirror автоматически синхронизирован с `42565c1c67c56ebb1be84215bd94d634dcdaa433`;
- отдельное решение владельца о новом controlled acceptance с новым лимитом либо принятии результата;
- только после отдельного разрешения — release tag и offline VPS deployment;
- production scheduler остается выключенным.

## 7. RC4 Calendar — локальная разработка без VPS blocker

RC3 `v0.1.0-rc3` выпущен на `14d3f535071639507a0cc4f9c66c126df541e6f0`; artifacts сохранены, тег не изменяется. VPS deployment отложен и не блокирует RC4.

Независимые MR:

1. Local demo launcher и roadmap;
2. Calendar architecture + read-only Yandex CalDAV provider — реализовано в `feat/kimi/calendar-provider`, 6 provider contract tests, Issue #6;
3. PostgreSQL sync/scheduler — `20261210_0003_rc4_calendar.py`, Issue #6, manual/auto sync, updates/deletions, 85 unit + 32 PostgreSQL integration;
4. Frontend calendar day/week/upcoming/conflicts — `feat/kimi/calendar-frontend`, 84 Vitest + 20 Playwright + 4 live skipped;
5. AI semantic analysis + общий mail/calendar Dashboard — `feat/kimi/calendar-ai-dashboard`, 85 backend unit + 33 PostgreSQL integration, 85 Vitest + 20 Playwright;
6. Full regression, RC4 docs и live acceptance protocol — `feat/kimi/rc4-final-regression`, 223 local tests passed, live Yandex NOT TESTED. Отдельно: self-hosted project runner и CI optimization без потери обязательных проверок; merge только после реально успешного CI.

RC5 handoff для Claude: `docs/RC5_TELEGRAM_NOTIFICATION_CONTRACT.md`, только план/фактический Calendar API без реализации Telegram.

Детерминированные conflicts/workload/deadlines вычисляются кодом без AI budget. Mock calendar не считается live integration. Production auto sync остается disabled.

## 8. RC5 Telegram — Claude Code

Claude Code параллельно отвечает за Telegram transport, account linking, notification outbox/worker, bot commands, digests и notification settings. Kimi не реализует этот scope и не объединяет Claude MR. Общие API/PostgreSQL/Alembic/scheduler/source-event changes фиксируются в Issues с уникальными migration IDs. После RC4 предоставляется фактический calendar notification contract для Claude.

## 9. RC6 Semantic memory — локальный search candidate

`docs/architecture/RC6_SEMANTIC_MEMORY.md` фиксирует PostgreSQL source of truth, optional Qdrant payload tenant partition, managed/local embeddings, incremental index/delete/rebuild и resource limits. !45 реализует providers; Draft MR **!46** (`feat/kimi/rc6-semantic-search`, commit `e2a283afb7d77970ceccfd4f18471d2a7a98d47d`) добавляет mappers, normalization/chunking, on-demand reconciliation и authorized `/semantic/index` + `/semantic/search` с frontend `/search`. Все results повторно проверяются через PostgreSQL organization/owner/hash.

PostgreSQL indexing outbox реализован в `integration/kimi/rc6-rc8` после опубликованного RC8 persistence. До его включения использовалась заменяемая локальная orchestration. Production Qdrant deployment и real GigaChat Embeddings не выполнялись. Russian mock benchmark и production quality gate задокументированы в `docs/SEMANTIC_RETRIEVAL_BENCHMARK.md`.

`docs/architecture/RC6_RC8_INDEXING_CONTRACT.md` и Issue #13 фиксируют порядок RC8 schema → RC6 indexing outbox и stable `recording_id/segment_id/item_id`. `docs/RC8_SEMANTIC_HANDOFF.md` — следующий этап Claude без изменения его веток Kimi.

## 10. RC7 Dialogue assistant — локальный read-only candidate

`docs/architecture/RC7_DIALOGUE_ASSISTANT.md` и Issue #14 описывают реализованный RAG: bounded retrieval/context, fresh PostgreSQL reads, structured claims/citations, insufficient context, prompt-injection isolation, separate budgets и `ConversationRepository`. В non-demo mode history и JSONB citations сохраняются в PostgreSQL; demo in-memory history честно возвращает `history_persisted=false`. Frontend `/assistant` поддерживает suggested/follow-up questions и meeting/mail citations. Внешние действия отсутствуют.

Persistent conversation history и indexing outbox созданы одной revision `rc6_20261214_0001` после `rc8_20261214_0001`; параллельные heads отсутствуют. Production semantic/assistant defaults disabled; mock providers production-запрещены. Live GigaChat quality/acceptance и production RC8 остаются отдельными этапами.

## 11. Stabilization и persistence preparation

`feat/kimi/rc6-rc7-stabilization` (Draft MR **!47**, actual source HEAD `0f157c8ababdfcc1a3a655477f3b8cc999ea5f78`) добавляет adversarial grounding checks, bounded in-memory history и `IndexingJobRepository`/worker с generation-based stale protection. RC8 persistence опубликован в !48 `e65fcd3b453328bb3cd04e843be7ddebb5257a1b`; PostgreSQL outbox/history реализованы следующей integration branch. `docs/architecture/RC6_INDEXING_OUTBOX.md` фиксирует фактический contract.

`docs/LOCAL_EMBEDDING_BENCHMARK.md` содержит реальные E5/MiniLM metrics на отдельных calibration/evaluation fixtures, licenses, model sizes, latency и RAM. Mock benchmark не повторяется без причин. Production quality acceptance и расширенный held-out набор остаются отдельными задачами.

Единая CI configuration включает !32 caching/rules/auto-cancel, все backend integration, PostgreSQL 17, Qdrant и pinned FFmpeg на Debian 13. Merge plan — `docs/RC4_RC5_INTEGRATION.md` §7.

## 12. RC6/RC8 persistence и финальная integration candidate

`integration/kimi/rc6-rc8` (**MR !49 ready for manual merge в `main`**) содержит !47 и !48 с сохранением истории Claude, merge conflict resolution для mail/calendar/search/assistant/meetings routes и линейную migration `rc6_20261214_0001`. Реализованы RC8 mappers, transactional outbox, retry/lease/fencing, deletion compensation, PostgreSQL history/citations и optional mock/local worker. E5 выбран предварительным optional candidate с model/index fingerprint; production dependency и downloads не добавляются.

Следующие шаги: ручной merge !49 владельцем в режиме **LOCAL PASS / CI BLOCKED** по **570 локальным проверкам**, проверка main/GitHub mirror/Alembic head, закрытие redundant MR только после ancestry proof и запуск всего приложения из main. Регистрация project runner по единому runbook остается инфраструктурной задачей; pipelines не объявляются успешными. Дополнительные hardening задачи: автоматическое heartbeat продление для длительных embedding jobs, расширенный held-out quality benchmark и production capacity/live acceptance без mock.

## 13. V1 product completion

!49 принят владельцем: `main` и GitHub mirror имеют merge `22738cc8198135f1ff6c4a0d615e2af58ffa4e27`, integration SHA `e6255fcacc78521a797ddf2f5c928943056af8e0`, head `rc6_20261214_0001`. История Kimi/Claude сохранена, redundant MR закрыты/merged со ссылкой на !49, ветки не удалены. Текущая работа идет в `feat/kimi/v1-product-completion`; Kimi — единственный активный агент.

Цель — не новые абстракции, а завершенные пользовательские сценарии, надежные workers, единый local/production configuration, полная приемка и offline `v1.0.0-rc.1`. Предыдущий режим — 570 local tests / CI BLOCKED. Реальные live/deployment шаги остаются отдельными и явно обозначаются.

## 14. Definition of Done

Готово = соответствующий небольшой MR + self-review + tests на итоговом diff + актуальные docs + зеленый CI + merge в пределах разрешения + обновленный `main` и mirror check. Mock-tested не называть live-подтвержденным; endpoint не называть завершенным пользовательским сценарием.
