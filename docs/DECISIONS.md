# Решения уровня bootstrap

- ADR-B01: GitLab.com — единственный upstream и площадка управления разработкой.
- ADR-B02: GitHub — downstream mirror, без двусторонней синхронизации.
- ADR-B03: Монорепозиторий для 4 участников: Python backend + бот + PWA frontend + docs + infra.
- ADR-B04: Защищенная main + Merge Request + ранний CI, без постоянной ветки develop.
- ADR-B05: CI собирает и проверяет только готовый backend scaffold. Frontend CI, deploy и secrets вводятся по мере реализации соответствующих модулей.
- ADR-B06: Локальные Docker Compose и .env не являются конфигурацией продакшена; пока нет auth, tenant isolation, HTTPS ingress, backups.

## Следующие задачи

1. Разработать модели PostgreSQL + Alembic и миграции.
2. Интегрировать aiogram 3 webhook и дедупликацию Telegram update.
3. Добавить React/Vite PWA и lock-file + frontend CI.
4. Подключить GigaChat API через провайдер и тестовые секреты CI.
5. Ввести self-hosted окружение pilot с HTTPS, резервным копированием, secrets management и деплоем.
6. Зафиксировать architecture v1.1 в `docs/architecture/` после утверждения командой.

## Актуализация 07.12.2026

Первоначальные «следующие задачи» выше сохранены как история bootstrap и в основном выполнены в Phase 1–7. Актуальный план находится в `docs/DEVELOPMENT_ROADMAP.md`.

- ADR-B05 дополнен: CI теперь включает backend unit/PostgreSQL integration, frontend lint/typecheck/unit/build и Playwright E2E. Deploy по-прежнему не выполняется автоматически из CI.
- ADR-B06 дополнен: подготовлены production Compose, Caddy HTTPS, backup/restore и VPS memory override; публичный staging доступен, но production operations остаются под контролем владельца.
- ADR-B07: принят модульный монолит FastAPI + PostgreSQL для первого vertical slice; Celery/Redis не добавлять без обоснованной потребности scheduler design.
- ADR-B08: GigaChat и Yandex разрабатываются через mock-tested adapters; LIVE результат создается только после валидного live provider response, DEMO не служит fallback при ошибке.
- ADR-B09: зоны владения разделены — Kimi backend/integrations/DB/infra, Claude Code frontend/UI/E2E. API_CONTRACT является общей точкой синхронизации.
- ADR-B10: префиксы веток `feat|fix/kimi/*` и `feat|fix/claude/*`; merge в main и production/live действия контролирует владелец.
