# Frontend — AI Executive Co-pilot

React + TypeScript + Vite + PWA. Интерфейс использует FastAPI и серверную HttpOnly cookie-сессию. API-ключи и GigaChat credentials в браузере отсутствуют.

## Команды

```bash
npm ci
npm run dev
npm run lint
npm run typecheck
npm test
npm run build
```

Vite proxy направляет `/api`, `/healthz` и `/readyz` на `http://127.0.0.1:8000`. Адрес можно изменить через `VITE_API_PROXY_TARGET`; для отдельного API origin production build использует `VITE_API_BASE_URL`.

## Playwright с реальным backend

1. Запустить PostgreSQL/API и synthetic seed согласно `docs/PHASE3_POSTGRES_AUTH.md`.
2. Установить Chromium: `npx playwright install chromium`.
3. Задать `E2E_DEMO_PASSWORD` в соответствии с локальным synthetic seed.
4. Выполнить `npm run test:e2e`.

Playwright запускает Vite и проверяет login → dashboard → source → logout и invalid credentials в desktop Chromium и mobile viewport. Тесты используют только synthetic учетную запись.

`e2e/yandex-integration.spec.ts` проверяет сценарий Яндекс Почты (connect → sync → обновленный Dashboard → source без внешней ссылки → revoke, ошибка IMAP-аутентификации 502, истекшая сессия) на browser route mocks по `docs/API_CONTRACT.md`. Эти тесты не требуют backend, реального ящика или GigaChat и не трогают login rate limit.

## Структура

- `src/lib/api.ts` — typed fetch client, `credentials: include`, structured errors.
- `src/auth/AuthContext.tsx` — server session lifecycle и session expiry.
- `src/pages/` — login, dashboard, интеграции (`/integrations`), source detail.
- `src/lib/integrations.ts` — подписи провайдеров/статусов и перевод ошибок integrations/Yandex API в сообщения UI.
- `src/lib/sourceLink.ts` — внешняя ссылка на источник показывается только для HTTPS URL; `source_url=null` дает понятное пустое состояние.
- `src/integrations/useYandexSync.ts` — ручная синхронизация с защитой от двойного запуска; после успеха страница перечитывает `GET /api/v1/dashboard`.
- `src/components/` — priority cards, action items, integrations, badges и UI states.
- `e2e/` — Playwright browser tests.

## Dashboard

- События сгруппированы по важности: «Срочно» ≥ 80, «Высокий» 60–79, «Средний» 40–59, «Низкий» < 40. Это UI-соглашение поверх `AttentionItem.score`, backend групп не задает.
- Поиск идет по AI-резюме, причине и действию, а после загрузки источника — также по теме и тексту письма. Фильтры: важность и `source_type`. Состояние фильтров хранится в URL (`?q=&priority=&source=`).
- Тип источника есть только в `SourceDetail`, поэтому Dashboard загружает `GET /api/v1/sources/{id}` для первых 200 событий (4 параллельных запроса). Кэш `src/sources/sourceStore.ts` живет в памяти защищенного layout и сбрасывается при logout; содержимое писем не пишется в browser storage.
- `e2e/dashboard-workspace.spec.ts` проверяет группы, поиск, фильтры, URL, preview, страницу источника с AI-анализом, empty и error states на route mocks.

## Яндекс Почта

- Пароль приложения существует только в состоянии поля формы до отправки, очищается сразу при submit и не пишется в browser storage, логи или URL.
- `connect` не проверяет IMAP-вход: после него UI показывает «Ожидает проверки», а подтверждение дает только успешная синхронизация.
- Для `NOT_CONFIGURED` API не различает «сохранено, не проверено» и «отключено», поэтому после перезагрузки страницы статус нейтральный — «Не подтверждено».

DEMO и LIVE данные визуально различаются. Не добавляйте реальные credentials, пользовательские данные или session tokens в исходники, screenshots и отчеты.
