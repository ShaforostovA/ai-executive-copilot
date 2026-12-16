# AI Executive Co-pilot — контекст проекта

Актуализировано: 07.12.2026. Этот документ объясняет продукт и текущую архитектуру; фактическая готовность и проверки находятся в `docs/CURRENT_STATE.md`.

## 1. Назначение и бизнес-цель

AI Executive Co-pilot — B2B SaaS-ассистент руководителя. Продукт должен собирать деловые события из подключенных источников, выделять требующее внимания, объяснять важность и предлагать следующее действие, сохраняя ссылку на первоисточник.

Первый измеримый результат — не общий AI-чат, а надежный вертикальный сценарий:

`вход → подключение Yandex Mail → синхронизация писем → GigaChat-анализ → Dashboard → исходное письмо → последующие автоматические синхронизации`.

Бизнес-ценность сценария:

- сократить время поиска важных событий в потоке сообщений;
- показать не только summary, но причину приоритета и конкретное действие;
- не отрывать пользователя от доказательства — исходного сообщения;
- гарантировать изоляцию организаций и владельцев;
- контролировать стоимость AI и не маскировать сбои внешних сервисов демонстрационными результатами.

## 2. Приоритеты продукта

1. **RC3 почтовый MVP:** выпущен, VPS deployment отложен и не блокирует разработку.
2. **RC4:** read-only Yandex Calendar CalDAV, общий mail/calendar Dashboard и локальное demo.
3. **RC5:** Claude Code — Telegram transport/notifications.
4. **RC6:** Kimi — Qdrant/семантическая память, PostgreSQL mappers, on-demand indexing и tenant-safe semantic search.
5. **RC7:** Kimi — локальный read-only RAG-ассистент с citations и in-memory history; persistent history и live acceptance отсутствуют.
6. **RC8:** Claude Code — стенографист, audio/transcription worker, meeting minutes/UI.
7. **Не относится к текущему этапу:** автономные действия от имени руководителя, публичная регистрация, password reset, полноценная admin-панель.

Наличие Qdrant/vector abstractions и transcription core в feature-ветках не означает production readiness. PostgreSQL остается источником истины; Qdrant рассматривается только как восстанавливаемый индекс. Production Qdrant, transcription worker и AI-чат не включены.

## 3. Текущая архитектура

Монорепозиторий и модульный монолит:

```text
Browser React/TS/Vite/PWA
        │ same-origin /api, HttpOnly cookie
        ▼
Caddy HTTPS → frontend Nginx → FastAPI
                                  │
                    ┌─────────────┼──────────────┐
                    ▼             ▼              ▼
              PostgreSQL 17   Yandex IMAP    GigaChat API
              SQLAlchemy      read-only       OAuth + JSON Schema
              Alembic         SSL             structured analysis
```

- `backend/src/copilot_api/core/`: настройки, security, request ID, CORS/CSRF, rate limit, error format.
- `backend/src/copilot_api/routers/`: HTTP API `/api/v1`, health/readiness.
- `backend/src/copilot_api/schemas/`: Pydantic-контракты.
- `backend/src/copilot_api/services/`: auth, Dashboard, AI workflow, Yandex use cases, maintenance.
- `backend/src/copilot_api/infrastructure/`: PostgreSQL repository/models, Fernet, IMAP, GigaChat и isolated semantic adapters.
- `backend/alembic/`: миграции PostgreSQL.
- `frontend/src/`: React Router, AuthContext, typed API client, Dashboard/source pages, unit/E2E tests.
- `infra/`: development/production Compose, Caddy, backup/restore и release scripts.

Production topology подготовлена как `Internet → Caddy → Nginx → FastAPI → PostgreSQL`. Наружу публикуются только 80/443; PostgreSQL остается внутренним сервисом. Для VPS 4 GB обязателен memory override `infra/compose.vps-4gb.yml`.

## 4. Доменная модель

- **Organization** — tenant, уникальный `slug`.
- **User** — владелец данных внутри организации; email уникален в организации.
- **AuthSession** — серверная сессия; в БД хранится SHA-256 hash токена, браузер получает только HttpOnly cookie.
- **Connection** — подключение источника владельца, состояние, последняя синхронизация и cursor.
- **IntegrationCredential** — Fernet ciphertext; plaintext password в БД не сохраняется.
- **SourceMessage** — исходное сообщение; уникальность `(organization_id, owner_id, source_type, external_id)` обеспечивает идемпотентность.
- **AnalysisResult** — один анализ на source: score 0–100, summary, importance reason, next step, model, origin.
- **AIRequest** — per-owner ledger для per-minute и UTC daily budget.

Все repository queries Dashboard/source/integrations фильтруют по `organization_id` и `owner_id`. Эти идентификаторы берутся из session principal, а не доверенного клиентского payload.

## 5. DEMO и LIVE

- `DEMO` обозначает synthetic fixture/input.
- `LIVE` устанавливается для результата только после успешного ответа provider и валидации structured output.
- GigaChat отключен по умолчанию (`COPILOT_GIGACHAT_ENABLED=false`).
- Ошибка provider не должна превращаться в DEMO analysis.
- Production запрещает DEMO repository и небезопасные cookies на уровне настроек.

Dashboard объединяет сохраненные AnalysisResult и SourceMessage, сортируя по убыванию score, затем по времени создания анализа. Sync сам возвращает только счетчики; для новых карточек клиент повторно запрашивает Dashboard.

## 6. Безопасность и эксплуатационные ограничения

- Пароли пользователей — salted scrypt hashes; session tokens — случайные значения с hash в БД.
- Cookie: `HttpOnly`, `SameSite=Lax`; `Secure` обязателен в production.
- Все mutating `/api/*` требуют разрешенный browser `Origin`; CORS — explicit origins без wildcard.
- Login ограничен per-IP in-memory sliding window; AI — PostgreSQL budget per owner.
- Yandex IMAP использует TLS, read-only folder selection и allowlist папок; по умолчанию только `INBOX`.
- Live smoke требует отдельного разрешения, технического аккаунта, synthetic данных и ограниченного числа запросов.
- Production secrets находятся вне Git. Backup/restore и rollback не эквивалентны: rollback image не отменяет миграции.

## 7. Командная модель

Kimi ведет общую архитектуру, RC4+RC5 integration, RC6 semantic memory, RC7 RAG и CI/CD; Claude Code — RC8 transcription/minutes/worker/UI и ранее реализованный RC5 Telegram/notifications. Общий API, PostgreSQL/Alembic и scheduler dependencies заранее фиксируются в `docs/API_CONTRACT.md` и GitLab Issues. Каждый работает в своей feature-ветке; Kimi не изменяет и не объединяет Claude MR. Подробности — `docs/TEAM_WORKFLOW.md` и `docs/RC8_SEMANTIC_HANDOFF.md`.
