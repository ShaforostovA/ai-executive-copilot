# Development Roadmap

Актуализировано: 07.12.2026. База — `main@59ea315`; сначала завершается team bootstrap, затем Yandex/GigaChat vertical slice. Архитектурные несовместимые изменения до merge bootstrap не начинать.

## 1. Этап 0 — общий bootstrap

Ветка `feat/kimi/team-bootstrap`:

- общие AGENTS/CLAUDE инструкции;
- актуальные project/current/API/workflow/handoff documents;
- воспроизведение 53 backend + 7 frontend unit + 4 E2E;
- независимые задачи для двух разработчиков.

Критерий выхода: MR проверен и объединен владельцем; оба агента используют один API_CONTRACT. Параллельно можно готовить отдельные ветки, не меняя существующий контракт.

## 2. Этап 1 — ручной вертикальный сценарий MVP

Цель: на технических аккаунтах и с отдельным разрешением live-smoke пользователь проходит login → connect → sync → AI results → source. До live-разрешения весь путь проверяется mock HTTP/IMAP и browser fixtures.

### Независимые задачи Kimi

| ID | Задача | API-зависимость | Критерии приемки |
|---|---|---|---|
| K1 | Yandex connect/sync error semantics | Существующий API, shape не менять | Regression tests для IMAP auth/network, disabled AI, GigaChat timeout/invalid output/rate limit; согласованные 400/429/500/502/503; отсутствие ложного CONNECTED |
| K2 | Batch/cursor retry safety | Существующий `YandexSyncResponse` | Provider failure и повторный sync не теряют сообщения, не дублируют source/analysis, не продвигают cursor мимо необработанного сообщения; тесты на partial batch |
| K3 | Ссылка на исходное письмо | Использовать существующий nullable `SourceDetail.source_url` | Безопасный HTTPS deep link либо обоснованное internal fallback; mock tests на формирование/serialization; frontend shape не меняется |
| K4 | Backend live-smoke протокол | Без нового runtime API | Только после отдельного разрешения: 1 synthetic GigaChat completion и read-only технический mailbox с limit 1; протокол без секретов/содержимого |
| K5 | Frontend audit remediation support | Не менять API | Отдельная задача по `cross-spawn`/`minimatch`: обновить lockfile, повторить unit/build/E2E/audit; не смешивать с feature |

K1 и K2 логически связаны и выполняются последовательно в одной backend-зоне. K3 можно вести отдельной веткой после K1/K2 merge, не меняя схему ответа. K4 не запускать автономно.

### Независимые задачи Claude Code

| ID | Задача | API-зависимость | Критерии приемки |
|---|---|---|---|
| C1 | Typed client для существующего API | `API_CONTRACT.md` без изменений | Методы integrations/Yandex (+ optional analysis для future), типы `YandexConnectRequest/Response`, `YandexSyncResponse`; unit tests errors и 204 |
| C2 | UI подключения Yandex | Connect/list/delete из существующего API | Email + app password + INBOX, no storage после submit, loading/error/success, 401/403/422/400 handling, revoke confirmation, accessibility |
| C3 | Ручная синхронизация и обновление Dashboard | `POST sync`, затем `GET dashboard` | Показать `imported_messages`, `analyzed_messages`, `last_uid`; disabled/429/500/502/503 states; refresh Dashboard после успеха; prevent double submit |
| C4 | Source/external link UX | Существующий `source_url: string \| null` | Internal source остается доступным; безопасная external link только при HTTPS URL; понятный empty state при null; unit tests |
| C5 | Browser tests vertical UI | Mock API routes без реальных секретов | Desktop/mobile: connect → sync → updated dashboard → source → revoke; invalid credentials и expired session; Playwright artifacts не коммитить |
| C6 | Dependency security maintenance | API не затрагивает | Координация с K5: один владелец lockfile change, audit + полный frontend suite |

C1 небольшой первый MR; C2/C3 можно реализовать вместе после него. C4 независим от backend K3, поскольку поле уже существует. C5 использует browser route mocks и не требует реальных API; отдельный integrated mock-backend сценарий согласовать с Kimi, если нужны test composition hooks.

### Совместная точка интеграции S1

После merge C2/C3 и K1/K2:

1. Запустить PostgreSQL + migrations + synthetic user.
2. Проверить browser flow на mock API без реальных внешних вызовов.
3. Проверить backend service flow с mock IMAP/provider на реальной PostgreSQL.
4. Сверить фактические requests/responses с API_CONTRACT.
5. Только затем, при разрешении владельца, выполнить K4 на технических аккаунтах.

Не добавлять production-only test bypass или auth bypass ради E2E.

## 3. Этап 2 — автоматическая синхронизация

Предусловие: ручной mock vertical slice стабилен, retry semantics K2 закрыты.

### Kimi

- Выбрать минимальный scheduler/worker design с учетом текущего модульного монолита и 4 GB VPS; не вводить Celery/Redis автоматически без необходимости.
- Per-connection scheduling, overlap protection, bounded batches, exponential retry без неограниченных paid calls.
- Сохранять last success/error и cursor; соблюдать per-owner AI budget и revoke.
- Логировать request/operation metadata без credentials, subjects, content и AI responses.
- Integration tests: два владельца/организации, concurrent ticks, revoked credentials, provider outage, UIDVALIDITY change, restart recovery.
- Обновить production Compose/resource budget и runbook отдельным MR.

### Claude Code

- Показать `last_sync_at` и существующие `status/detail`; не выдумывать server-side progress, которого API не возвращает.
- Реализовать явный refresh и, после согласования, polling только видимого Dashboard с cleanup и backoff.
- Обработать появление/исчезновение результатов без потери UI state; unit/E2E на degraded/error/empty states.
- Если потребуется server progress, next sync time или новые error fields — сначала additive API change proposal.

### Приемка этапа

Новое mock-письмо появляется на Dashboard без ручного sync, повторные ticks не вызывают повторный paid analysis, revoke останавливает обработку, outage виден пользователю и восстанавливается без дублей.

## 4. Этап 3 — live acceptance и release

Только с разрешения владельца:

1. Один ограниченный GigaChat synthetic smoke.
2. Read-only Yandex technical mailbox с минимальным числом synthetic писем.
3. Полный UI сценарий на staging без публикации содержимого.
4. Проверить автоматическую синхронизацию и стоимость/budget.
5. Backup перед обновлением, offline images через !10/его merged successor, rollback plan.
6. Обновить CURRENT_STATE и HANDOFF фактическими результатами; создать следующий release candidate только после review.

## 5. Последующие этапы

После принятия Yandex MVP, каждый отдельным discovery + MR:

1. Календарь.
2. Telegram connector/bot.
3. Qdrant и семантический поиск.
4. AI-чат с источниками и budget.
5. Стенографист.

Нельзя начинать эти направления ценой незавершенной изоляции, retry safety, live acceptance или автоматической синхронизации основного сценария.

## 6. Правило готовности задачи

Готово = код + тесты + актуальные API docs + воспроизводимая проверка на итоговом diff + HANDOFF + зеленый MR pipeline. Mock-tested не называть live-подтвержденным; наличие endpoint не называть завершенным пользовательским сценарием.
