# Протокол совместной приемки RC4 + RC5

Назначение: проверка объединенного кандидата «RC4 Яндекс Календарь (Kimi) + RC5 Telegram и уведомления (Claude)» перед merge в `main`. Выполняют владелец и Kimi; Claude подготовил протокол и прогнал автоматическую часть локально (раздел 11).

Ограничения: только локальная среда или изолированный staging; synthetic данные; mock-провайдеры календаря, почты, AI и Telegram. Реальные Telegram, Яндекс IMAP/CalDAV и GigaChat не вызываются, реальные токены и пароли не используются, VPS и production secrets не затрагиваются, release tag не создается, merge в `main` — только владелец после PASS.

## 0. Исходное состояние

| Компонент | Ветка | Commit |
|---|---|---|
| main | `main` | `7cfb782` |
| RC4 (финальная) | `feat/kimi/rc4-final-regression` (MR !33, вобрала !28–!31) | `220f017` |
| RC5, этапы 1–8 | `feat/claude/rc5-telegram-architecture` … `feat/claude/rc5-review-hardening` | см. `docs/RC5_HANDOFF.md` |

Окружение: Python 3.13 + `backend/requirements.lock`, Node 22 / npm 10, PostgreSQL 17 (у Claude — 16, Docker Hub недоступен), Docker + Compose v2, Linux или WSL2. Команды ниже — bash из корня репозитория.

## 1. Сборка кандидата (локально, без push)

```bash
git fetch origin
git switch -c integration/rc4-rc5-candidate origin/main
git merge --no-ff origin/feat/kimi/rc4-final-regression
git merge --no-ff origin/feat/claude/rc5-review-hardening
```

Ожидаемо два конфликта, оба — «оставить обе стороны»:

| Файл | Разрешение |
|---|---|
| `backend/src/copilot_api/routers/__init__.py` | импорты `calendar_router, integration_router` (RC4) **и** `telegram_router`, `notifications_router` (RC5); все `include_router` обеих сторон |
| `frontend/src/pages/IntegrationsPage.tsx` | импорт `YandexCalendarIntegration` и `TelegramIntegrationCard`; в разметке карточка календаря, затем `<TelegramIntegrationCard />` |

Любой другой конфликт — **STOP**, передать Kimi и Claude.

Merge revision Alembic (пустая):

```bash
cd backend
alembic merge -m "merge RC4 calendar and RC5 telegram" \
  --rev-id 20261210_0004_merge_rc4_rc5 20261210_0003 rc5_20261210_0002
alembic heads          # ровно одна строка: 20261210_0004_merge_rc4_rc5 (head)
grep -c "def upgrade" alembic/versions/20261210_0004_merge_rc4_rc5_*.py   # 1, тело pass
git add -A && git commit -m "chore: merge RC4 and RC5 migration heads"
```

**PASS:** один head; файл merge revision содержит только `pass` в `upgrade/downgrade`.

## 2. Миграции RC3 → кандидат с сохранением почтовых данных

Отдельная пустая БД (не production):

```bash
export COPILOT_DATABASE_URL=postgresql+asyncpg://copilot_test:<локальный пароль>@127.0.0.1:5432/copilot_accept
export COPILOT_ENVIRONMENT=development COPILOT_USE_DEMO_REPOSITORY=false COPILOT_DEMO_SEED_PASSWORD=<локальный демо-пароль>
PSQL="psql postgresql://copilot_test:<пароль>@127.0.0.1:5432/copilot_accept -tAc"
FP="SELECT (SELECT count(*) FROM organizations)||'/'||(SELECT count(*) FROM users)||'/'||(SELECT count(*) FROM source_messages)||'/'||(SELECT count(*) FROM analysis_results)||'/'||(SELECT count(*) FROM connections)||'/'||(SELECT md5(string_agg(id::text||title||content, ',' ORDER BY id)) FROM source_messages)"

cd backend
alembic upgrade 20261126_0002                 # состояние RC3
python scripts/seed_demo_data.py              # synthetic почтовые данные
$PSQL "$FP"                                    # (A) отпечаток RC3
alembic upgrade head && alembic current        # 20261210_0004_merge_rc4_rc5 (head) (mergepoint)
$PSQL "$FP"                                    # (B) == (A)
alembic downgrade 20261126_0002 && $PSQL "$FP" # (C) == (A); таблиц calendar_* и notification_* нет
alembic upgrade head
```

Для более полного набора данных до шага (A) можно выполнить почтовую синхронизацию и анализ через `mock_vertical_slice_server.py` (раздел 5) на ревизии RC3.

**PASS:** (A) = (B) = (C); `downgrade` и повторный `upgrade` без ошибок; `SELECT count(*) FROM information_schema.tables WHERE table_name IN ('calendar_events','notification_outbox')` = 0 после (C) и 2 после `upgrade head`.

## 3. Backend: полный suite и все PostgreSQL integration tests

```bash
cd backend
ruff check src tests alembic && ruff format --check src tests alembic
python -m compileall -q src && pip check
COPILOT_TEST_DATABASE_URL=postgresql+asyncpg://…/copilot_test pytest -q tests
```

Integration tests пересоздают схему (`downgrade base` → `upgrade head`) — использовать отдельную тестовую БД.

**PASS (эталон Claude, PG16):** `208 passed, 1 skipped` — 1 skip это `test_rc4_feed_reports_missing_rc4`, он по замыслу выполняется только без RC4. В том числе обязаны пройти: `test_postgresql_auth.py` (RC3), тесты RC4, `test_rc5_*_postgres.py`, **`test_rc5_rc4_adapter_postgres.py`** (уведомления по реальным таблицам RC4, включая перенос и удаление события). Ноль failed/error.

Важно для CI: текущий `backend:integration` запускает только `test_postgresql_auth.py`; для приемки запускать всю папку `tests` (Issue «RC5: запуск PostgreSQL tests …»).

## 4. Frontend: lint, типы, Vitest, сборка

```bash
cd frontend
npm ci && npm run lint && npm run typecheck && npm test && npm run build && npm audit --audit-level=high
```

**PASS:** Vitest `101 passed` (эталон кандидата), сборка Vite/PWA без ошибок, audit без high/critical.

## 5. Совместный Playwright desktop/mobile

Backend — `backend/scripts/mock_vertical_slice_server.py` (mock почта, mock календарь, mock AI), как в CI. Каждый проект запускается **на свежей БД** и с поднятым AI-лимитом:

```bash
export COPILOT_SESSION_COOKIE_SECURE=false COPILOT_LOGIN_RATE_LIMIT_ATTEMPTS=100 \
  COPILOT_ALLOWED_ORIGINS=http://127.0.0.1:5173 COPILOT_GIGACHAT_ENABLED=false \
  COPILOT_GIGACHAT_REQUESTS_PER_MINUTE=100 COPILOT_GIGACHAT_DAILY_REQUEST_LIMIT=1000
for project in chromium-desktop chromium-mobile; do
  # пересоздать БД copilot_test, затем:
  (cd backend && alembic upgrade head && python scripts/seed_demo_data.py)
  python backend/scripts/mock_vertical_slice_server.py & SERVER=$!
  sleep 5
  (cd frontend && E2E_DEMO_PASSWORD=<демо-пароль> npx playwright test --project=$project)
  kill $SERVER
done
```

**PASS (эталон кандидата):** desktop `13 passed, 2 skipped`; mobile `13 passed, 2 skipped` (skipped — live-сценарии без `E2E_LIVE`).

Известная особенность RC4 (воспроизводится и на чистой `feat/kimi/rc4-final-regression` без RC5): при одном запуске обоих проектов на общей БД и лимите по умолчанию (`3` AI-запроса в минуту) календарная синхронизация получает `429`, а мобильный vertical slice зависит от состояния после desktop-прогона — 3 failed. Это не дефект RC5; рекомендация для Kimi — изолировать БД между проектами в CI или поднять лимит в E2E-окружении.

## 6. Docker builds

У Claude не выполнялись (Docker Hub недоступен). Выполняет владелец или Kimi:

```bash
docker build -f backend/Dockerfile -t copilot-api:rc4-rc5 backend
docker build -f frontend/Dockerfile -t copilot-web:rc4-rc5 frontend
docker run --rm copilot-api:rc4-rc5 python -c "import copilot_api.services.calendar, copilot_api.telegram.__main__, icalendar"
```

Пути Dockerfile сверить с `.gitlab-ci.yml` (job сборки образов). **PASS:** обе сборки успешны; импорт календаря RC4, Telegram-модуля RC5 и `icalendar` из нового lock выполняется в образе.

## 7. Compose validation

```bash
docker compose --env-file .env.example -f infra/compose.dev.yml config --quiet
docker compose --env-file .env.example -f infra/compose.dev.yml -f infra/compose.local-demo.yml config --quiet
docker compose --env-file .env.example -f infra/compose.prod.yml config --quiet
docker compose --env-file .env.example -f infra/compose.prod.yml -f infra/compose.vps-4gb.yml config --quiet
docker compose --env-file .env.example -f infra/compose.prod.yml -f infra/compose.release-smoke.yml config --quiet
docker compose --env-file .env.example -f infra/compose.prod.yml -f infra/compose.vps-4gb.yml \
  -f infra/compose.telegram.yml --profile telegram config --quiet
```

**PASS:** все 6 команд без ошибок (у Claude — PASS). `compose.local-demo.yml`, `compose.vps-4gb.yml`, `compose.release-smoke.yml` — overlay-файлы и отдельно не валидируются.

## 8. Функциональные сценарии (mock)

Запуск: БД `upgrade head` + seed; `mock_vertical_slice_server.py` с переменными раздела 5 и дополнительно

```bash
export COPILOT_TELEGRAM_TRANSPORT=mock COPILOT_TELEGRAM_BOT_USERNAME=copilot_demo_bot \
  COPILOT_TELEGRAM_WEB_APP_URL=http://127.0.0.1:5173
```

frontend `npm run dev`, отдельный терминал с теми же переменными: `PYTHONPATH=backend/src python -m copilot_api.telegram worker`. Сообщения mock-бота видны в карточке Telegram на странице «Интеграции».

| # | Сценарий | Шаги | Ожидаемый результат |
|---|---|---|---|
| F1 | Привязка | «Интеграции» → Telegram → «Подключить Telegram» → «Имитировать /start в Telegram» → «Подтвердить» | ответ бота «Запрос на подключение получен…», после подтверждения статус «Подключено»; одноразовость кода — `test_token_is_single_use_expires_and_requires_private_chat` |
| F2 | Почтовое уведомление | «Уведомления»: «Минимальная оценка важности» 0, режим «Стандартный», «Сохранить настройки». Затем синхронизация и анализ Яндекс Почты (mock) как в vertical slice | в течение 1–2 циклов worker (5 с) карточка показывает «Срочное письмо»/«Важное событие» с AI-резюме; в истории доставки — «Доставлено»; тела письма в тексте нет |
| F3 | Приватность | режим «Минимальный», новый анализ | в сообщении только оценка, время и ссылка, без темы и резюме |
| F4 | Календарное уведомление | подключить mock Яндекс Календарь, выбрать календари, синхронизировать | сообщение «Конфликт расписания» (две пересекающиеся DEMO-встречи завтра) ровно одно; повторная синхронизация не дает второго; в «Уведомлениях» календарные категории «доступны» |
| F5 | Дайджест | «Вечерняя сводка»: включить, время = текущее локальное минус 5 минут | одно сообщение «Вечерняя сводка» с блоком «Встречи» (DEMO-встречи завтра), «Конфликтов расписания: 1»; без описаний событий; повтор в тот же день не приходит |
| F6 | Изменение и отмена встречи | mock-провайдер RC4 не меняет события из UI; сценарий покрыт автоматически: `pytest -q tests/integration/test_rc5_rc4_adapter_postgres.py tests/integration/test_rc5_calendar_postgres.py` | перенос: старое напоминание отменено/исправлено («Время события изменилось»), новое с пометкой «время/срок изменен»; отмена: queued → «Отменено», доставленное отредактировано «Событие отменено…»; повторов нет |
| F7 | Тестовое уведомление | карточка Telegram → «Отправить тестовое уведомление» | «Тестовое уведомление … Режим содержимого: …» в карточке |
| F8 | Отключение Telegram | включить тихие часы на весь день → вызвать новое уведомление (F2) → оно «Отложено»; затем в карточке Telegram «Отключить» → «Да, отключить» | отложенное становится «Отменено · Telegram отключен»; после отключения новые уведомления не создаются; повторная привязка возможна только новым кодом |
| F9 | Изоляция организаций | seed создает одного пользователя, поэтому проверка автоматическая: `pytest -q tests/integration/test_rc5_review_postgres.py::test_shared_queue_never_crosses_organizations tests/integration/test_postgresql_auth.py::test_repository_enforces_owner_and_tenant_isolation` | общая очередь не отдает данные другой организации; подмененный `analysis_id` → «Пропущено», сообщений нет |

## 9. Критерии приемки

- Разделы 1–7: все PASS, ноль failed/error, ровно один Alembic head.
- Раздел 8: F1–F9 PASS.
- Нет вызовов внешних API (логи mock-сервера и worker без обращений к `api.telegram.org`, `caldav.yandex.ru`, `imap.yandex.ru`, GigaChat).
- В логах нет токенов, паролей, `href` CalDAV и текстов писем.
- GitLab CI на self-hosted runner — отдельный обязательный шаг владельца после восстановления runner (#7); до этого статус **CI BLOCKED**, не PASS.

## 10. Протокол результатов

| Раздел | Исполнитель | Дата | Результат | Примечание |
|---|---|---|---|---|
| 1. Сборка кандидата, merge revision | | | | |
| 2. Миграции RC3 → кандидат | | | | |
| 3. Backend + PostgreSQL | | | | |
| 4. Frontend | | | | |
| 5. Playwright desktop / mobile | | | | |
| 6. Docker builds | | | | |
| 7. Compose | | | | |
| 8. F1–F9 | | | | |
| CI (self-hosted runner) | | | | |

## 11. Предварительный прогон Claude (10.12.2026, локально, PG16)

Кандидат собран локально из `origin/feat/kimi/rc4-final-regression@220f017` и `feat/claude/rc5-review-hardening`, не публиковался:

- конфликты только в двух файлах раздела 1; merge revision → 1 head;
- миграции RC3 → кандидат → RC3: отпечаток почтовых данных неизменен (`1/1/1/1/1/6193…9deb`);
- backend **208 passed, 1 skipped**; frontend lint/typecheck PASS, Vitest **101 passed**, build PASS;
- Playwright: desktop **13 passed / 2 skipped**, mobile **13 passed / 2 skipped** (по процедуре раздела 5);
- compose: 6/6 PASS; Docker builds — не выполнялись (нет доступа к Docker Hub);
- сценарии F1–F9 вручную не выполнялись (нужен браузер владельца); F4–F6 подтверждены автоматическими тестами.
