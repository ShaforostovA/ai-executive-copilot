# v1.0.0-rc.1 — release notes и acceptance protocol

## Обновление от 18 декабря · MR !50

Программная версия 6049e28 прошла локальную регрессию. Состояние ограничений и проверки — [CURRENT_STATE](CURRENT_STATE.md). Новое рабочее пространство [LIVE](LOCAL_LIVE.md) запускается отдельно от демонстрационного. Добавлены подбор времени и подтверждаемая запись CalDAV без приглашений, импорт разрешённых сообщений боту, ручные приоритеты и скрытие карточек, завершение поручений и повторный анализ расшифровки. Исправлены геометрия календаря и уведомлений, расход памяти worker и сбой сохранения при пустом протоколе.

Для обновления требуются три миграции по v1_20261217_0003 включительно. До старта сделайте проверенную резервную копию по [руководству администратора](ADMIN_GUIDE.md). Реальные внешние интеграции ожидают допуска. Offline-поставка под новый SHA ещё не собрана, её запуск запланирован после визуального согласования. Данные прежней сборки ниже исторические.

### Предыдущая проверка и порядок сборки

Статус: **локальный release candidate, не окончательный v1.0.0**. Release tag, VPS deployment и реальные платные внешние вызовы не выполняются. Cloud CI может оставаться `ci_quota_exceeded`: это не successful pipeline и не функциональный test failure.

## 1. Основной объем

- FastAPI/PostgreSQL 17/Alembic, server cookie sessions, CSRF/CORS/rate limits и tenant/owner isolation.
- React/TypeScript/Vite/PWA: Dashboard, Calendar, Meetings, Search, Assistant, Integrations и notification settings с responsive states.
- Read-only Yandex IMAP/CalDAV lifecycle, verify/sync/revoke, idempotency и bounded schedulers.
- Structured GigaChat analysis, явные сроки писем, `EMAIL_DEADLINE` за 24/2 часа, Telegram outbox/digests/privacy и `MEETING_READY`.
- RC8 upload/consent/queue/worker, supported audio formats, cancellation/retry/recovery, player/Range/timecodes, transcript/minutes editing, decisions/actions, confirmation, export и retention/delete.
- Semantic PostgreSQL outbox для mail/calendar/meetings, Qdrant/local demo store, heartbeat/lease tokens/fencing/retry и startup reconciliation.
- Persistent assistant history/list/restore/delete, follow-up, bounded context, citations и insufficient-context state.
- Dashboard содержит настоящие meeting action items без фиктивных AnalysisResult. DEMO origin сохраняется через AI workflow.
- Production GigaChat minutes использует shared owner AI budget и bounded map-reduce. Mock/live статусы разделены.

## 2. Локальная проверка

Последний полный Windows regression перед release packaging:

| Проверка | Результат |
|---|---:|
| Backend unit + PostgreSQL integration + real Qdrant | **434 passed** |
| Frontend Vitest | **122 passed** |
| Playwright desktop/mobile, mock/local backend | **32 passed** |
| Worker concurrency series | **90/90 passed** |
| External live Playwright | 4 skipped, **не PASS** |
| Ruff/format/compileall/pip check | PASS |
| ESLint/TypeScript/production build | PASS |
| npm audit | 0 vulnerabilities |
| Production security/backup/restore/Fernet smoke | PASS |
| Full mock orchestration/worker restart/volume preservation | PASS |

Optional local models, отдельно от mock:

- faster-whisper-small: 2/2 runs ok, RTF 0.1406, peak RSS 545 MiB; WER 0.68/CER 0.2216 на robotic synthetic Russian TTS — техническая работоспособность есть, качество не принято.
- multilingual-e5-small extended calibration/evaluation: Recall@5/MRR 1.0, no-answer FP 0, isolation violations 0; peak RSS ~1.20 GiB. Это synthetic benchmark, не production-quality acceptance.

### Повторная локальная приёмка 16.12.2026

**LOCAL PASS / CI BLOCKED**. Изменения после исходной регрессии 436/2 включают тест разделения настроек Telegram. API принимает username без bot token, сервис доставки по-прежнему требует token. В Full выровнены STT provider, порядок инициализации тома и настройки AI для протокола. Загрузчик поддерживает текстовый и бинарный формат sidecar sha256sum, сверяет внешний и вложенный manifest и image IDs.

- Python 3.13 Linux, PostgreSQL 17, Qdrant — **437 passed, 2 skipped**. Пропущены альтернативный путь без RC4 и benchmark без faster-whisper в тестовом образе. Ruff, format, compileall и pip check прошли. Есть предупреждения Starlette TestClient о httpx и httpx о строковом verify.
- npm ci, ESLint, TypeScript, Vitest **122**, production build, npm audit **0**. npm предупреждает об окончании поддержки ESLint 9.39.5.
- Playwright **32** на Chromium desktop/mobile, включая upload, очередь, mock STT, протокол и удаление. Проверены вход, mock IMAP/CalDAV, AI, Dashboard, Telegram UI, поиск, ссылки и история. Уведомления и сроки дополнительно проверены backend-тестами. После перезапуска локального demo повторно получен ответ с цитатой без ручной индексации. Внешние live-сценарии исключены из этого прогона.
- GitLab Secrets 7.44.1, стандартные правила 0.30.0, снимок Git — 0 findings. Первое прежнее совпадение относится к локальному env для проверки профилей вне Git, второе к тесту недоступной БД. Из тестового URL убраны ненужные реквизиты. Сканирование снимка не проверяет всю историю.
- Проверены Compose base, minimal, Telegram, transcription, full и compute. При отключённой сети и синтетических параметрах инициализированы production API и оба STT pipeline. С mock overlay проверены PostgreSQL, Qdrant, API, Telegram service, heartbeat и restart API/worker.
- Проверены HTTPS с локальным CA, CORS, CSRF 403, cookie flags, 429, memory limits, pg_dump/restore и Fernet. Для внутреннего CA использован Schannel с best-effort проверкой отзыва. На отдельной синтетической БД применены обе миграции от rc6_20261214_0001 до v1_20261216_0001. Дамп до миграций восстановлен в другую БД и проверен кодом main. Откат production-узла не выполнялся.

Точный SHA и контрольные суммы записываются снаружи архива в manifest, sidecars и MR. Сборка не создаёт Git tag.

### Исправление запуска Windows от 17.12.2026

На 039616c при занятом порте ранний `compose ps` выполнялся без переменных PostgreSQL. В Windows PowerShell 5.1 перенаправление stderr при ErrorActionPreference=Stop прерывало запуск. Подготовка окружения унифицирована для запуска и остановки. Проверены чистая сессия, конфликт порта, уже работающий PostgreSQL демо, недоступный Docker, изоляция Compose от внешнего env и перезапуск с сохранением данных. Полные проверки выше относятся к предыдущей версии приложения. Для новой поставки сверяйте SHA и хеши с MR !50.

## 3. Запуск

Полный demo без внешних API:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Start-LocalDemo.ps1 -PostgresPort 55435
```

Остановка с сохранением данных:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\infra\scripts\Stop-LocalDemo.ps1
```

Пользовательские сценарии: `USER_GUIDE.md`. Admin/deployment/backup/rollback: `ADMIN_GUIDE.md`, `PRODUCTION_RUNBOOK.md` и `PRODUCTION_PROFILES.md`.

## 4. Production resources

- Minimal текущий VPS 2 vCPU/3.8 GiB: только lightweight base; semantic/assistant/STT/Telegram выключены по умолчанию.
- Full: предварительная оценка 4 vCPU/8 GiB, не доказанная production soak. Qdrant и local STT не следует добавлять к текущему VPS без нового ресурса.
- Separate compute: внешний PostgreSQL и реально общий audio filesystem обязательны; одинаковые Docker volume names на разных хостах недостаточны.
- Production downloads тяжелых моделей запрещены. Pinned model weights размещаются заранее и монтируются read-only.

## 5. Известные ограничения и оставшиеся действия владельца

- Принять один итоговый MR после просмотра exact SHA и acceptance evidence.
- Восстановить GitLab CI capacity/project runner; `ci_quota_exceeded` не считается успешным CI.
- Выполнить controlled live GigaChat/Yandex IMAP/CalDAV/Telegram acceptance с отдельными credentials и разрешением на платные вызовы.
- Провести STT quality acceptance на разрешенной естественной русской речи; synthetic WER/CER не принимается как production quality.
- Проверить embedding dimension, fingerprint и retrieval на реальном корпусе; small synthetic benchmark не гарантирует качество.
- Выполнить production deployment и resource/soak acceptance на выбранном профиле только после отдельного разрешения.
- Не создавать окончательный `v1.0.0` до завершения этих проверок и решения владельца.

## 6. Offline artifacts

Builder: `infra/scripts/build_offline_release.sh v1.0.0-rc.1`. Он требует clean committed worktree и собирает linux/amd64 images для API, frontend, PostgreSQL, Caddy, Qdrant и transcription worker/local layers. Manifest содержит exact commit, image IDs, image archive SHA-256, Alembic head и `model_weights_included=false`.

Файлы создаются в `.release-smoke/` (ignored): `copilot-images-v1.0.0-rc.1.tar`, `copilot-release-v1.0.0-rc.1.tar.gz`, manifest и SHA-256 sidecars. Точные размеры/checksums указываются в финальном отчете, а не зашиты заранее. Offline import проверяется `infra/scripts/offline_load.sh`; команда предназначена для разрешенного сервера, не для автоматического VPS deployment.
