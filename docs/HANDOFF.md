# Handoff — Yandex integration lifecycle

Дата: 08.12.2026.

База: `origin/main@a1e70f6f124861bd70919e1145729d361f32953e`.

Ветка: `feat/kimi/integration-lifecycle`.

## 1. Предыдущее состояние

- MR !10–!14 объединены: offline deployment, team docs, Yandex sync reliability, frontend integration UI и dependency remediation.
- Backend ручной синхронизации уже имеет per-message cursor, idempotency, advisory lock и regression tests для concurrency/cancellation/pool/save failure.
- Frontend !13 реализует connect/sync/revoke и совместим с additive полем `credentials_configured`.
- История предыдущих этапов и handoff сохранена в Git history и `docs/CURRENT_STATE.md` из документационного MR !15.

## 2. Текущая задача и Issues

Реализация закрывает backend lifecycle Issues #1–#3 без scheduler и без frontend changes.

Предложение контракта зафиксировано заранее:

- [Issue #1 — replace/revoke lifecycle](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/work_items/1#note_4422886898);
- [Issue #2 — credentials/status semantics](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/work_items/2#note_4422887113);
- [Issue #3 — independent IMAP verification](https://gitlab.com/ai-executive-copilot-team/ai-executive-copilot/-/work_items/3#note_4422887415).

## 3. Реализовано

- `IntegrationStatus.credentials_configured: boolean` — additive field, вычисляется outer join с ciphertext без N+1; для providers без credentials — `false`.
- `NOT_CONFIGURED + false` означает revoked/нет credentials; `NOT_CONFIGURED + true` — credentials сохранены, но IMAP еще не подтвержден.
- `POST /api/v1/integrations/yandex/verify` выполняет только IMAP login + `SELECT allowed_folder readonly=True`: без UID SEARCH/FETCH, содержимого писем, GigaChat и AI budget.
- Verify имеет per-owner rate limit, по умолчанию 5 attempts/60 seconds (`COPILOT_YANDEX_VERIFY_RATE_LIMIT_ATTEMPTS`).
- Connect сохраняет прежнее поведение без IMAP-вызова. Replace обновляет ciphertext, сбрасывает cursor/`last_sync_at` и устаревший detail.
- Revoke удаляет ciphertext/provider account; повторный connect не наследует текст revoked или прежней sync.
- Успешная IMAP verification/fetch устанавливает `CONNECTED`; auth failure — `ERROR`, временная IMAP/network ошибка — `DEGRADED`.
- Connect/verify/sync/revoke используют общий per-owner advisory lock, включая verify↔revoke race; после revoke не остается ложный `CONNECTED`.
- AI/provider/budget failures не меняют mailbox status. `last_sync_at` обновляется только после полностью успешной sync и сохраняется при ошибках.
- `docs/API_CONTRACT.md` содержит точную новую семантику и error responses.

## 4. Проверки

Выполнены только mock IMAP/mock GigaChat и одноразовый PostgreSQL 17:

- **57 backend unit tests**, включая verify router, rate limit и IMAP adapter без message fetch;
- **22 PostgreSQL integration tests**, включая connect→sync→replace, connect→revoke→connect, verification, encryption, verify↔revoke race, error states, AI budget и tenant/owner isolation;
- **79 backend tests всего**;
- Ruff check и Ruff format — успешно.

Проверено, что email/app password отсутствуют в ciphertext, error detail, API responses и логах verify. Реальные внешние API и VPS не вызывались.

## 5. API compatibility

Additive изменения:

1. `IntegrationStatus.credentials_configured: boolean`;
2. `POST /api/v1/integrations/yandex/verify` с существующим `YandexConnectResponse`;
3. `429 Too many credential verification attempts.` и `503 Mailbox verification failed.` для нового endpoint.

Существующие connect/sync/revoke paths и request/response shapes сохранены. Frontend !13 может игнорировать новое поле. Отдельная кнопка «Проверить подключение» требует следующего frontend MR после backend review.

## 6. Оставшиеся задачи

- #4: отдельно согласовать source type/title API proposal без N+1.
- Yandex deep link остается `null` до подтвержденного mapping IMAP UID → web message ID.
- Scheduler не реализован и требует отдельного design/MR.
- Live GigaChat и реальный technical mailbox acceptance — только после разрешения владельца.
- Документационный MR !15 остается отдельным от этой функциональной ветки.

## 7. Следующий агент

1. Обновить `origin/main` и проверить merge этого lifecycle MR и !15.
2. Claude Code может использовать `credentials_configured` для устранения локального `LocalKnowledge` fallback и добавить verify action по `docs/API_CONTRACT.md`.
3. Kimi продолжает #1–#4/scheduler только отдельными задачами от актуального `main`, без изменения чужих веток.
4. Не выдавать mock verification за live acceptance и не логировать credentials.
