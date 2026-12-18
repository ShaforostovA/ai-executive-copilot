import { expect, test } from "@playwright/test";
import type { Page, Route } from "@playwright/test";
import type { AttentionItem, Digest, IntegrationStatus, Principal, SourceDetail } from "../src/types";

/*
 * Browser-level vertical flow for Yandex Mail against route-mocked API responses that follow
 * docs/API_CONTRACT.md. No real backend, mailbox, GigaChat or secrets are involved.
 */

test.use({ serviceWorkers: "block" });

const APP_PASSWORD = "synthetic-app-password-e2e";
const WRONG_PASSWORD = "synthetic-wrong-password";

const principal: Principal = {
  user_id: "22222222-2222-4222-8222-222222222222",
  organization_id: "11111111-1111-4111-8111-111111111111",
  organization_slug: "demo",
  email: "demo@example.test",
};

interface MockState {
  authenticated: boolean;
  yandex: IntegrationStatus | null;
  password: string | null;
  items: AttentionItem[];
  sources: Map<string, SourceDetail>;
  connectRequests: Array<{ body: unknown; origin: string | undefined; contentType: string | undefined }>;
  syncCalls: number;
  verifyCalls: number;
  verifyErrorStatus: 429 | 502 | 503 | null;
  expireOnSync: boolean;
}

function errorBody(code: string, message: string) {
  return { error: { code, message, request_id: `e2e-${code}` } };
}

async function json(route: Route, status: number, body?: unknown) {
  if (status === 204) return route.fulfill({ status });
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

async function mockApi(page: Page): Promise<MockState> {
  const state: MockState = {
    authenticated: true,
    yandex: null,
    password: null,
    items: [],
    sources: new Map(),
    connectRequests: [],
    syncCalls: 0,
    verifyCalls: 0,
    verifyErrorStatus: null,
    expireOnSync: false,
  };

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    if (path === "/api/v1/system/services") return json(route, 200, []);
    if (path === "/api/v1/integrations/yandex/folders") return json(route, 200, ["INBOX"]);

    if (path === "/api/v1/auth/logout" && method === "POST") {
      state.authenticated = false;
      return json(route, 204);
    }
    if (!state.authenticated) return json(route, 401, errorBody("unauthorized", "Authentication required."));

    if (path === "/api/v1/auth/me") return json(route, 200, principal);
    if (path === "/api/v1/integrations/yandex/scheduler" && method === "GET") {
      return json(route, 200, {
        enabled: false,
        active: false,
        interval_seconds: 300,
        max_concurrent_syncs: 2,
      });
    }
    if (path === "/api/v1/integrations" && method === "GET") {
      return json(route, 200, state.yandex ? [state.yandex] : []);
    }
    if (path === "/api/v1/meetings/action-items" && method === "GET") {
      return json(route, 200, []);
    }
    if (path === "/api/v1/dashboard" && method === "GET") {
      const digest: Digest = {
        digest_id: "33333333-3333-4333-8333-333333333333",
        generated_at: new Date().toISOString(),
        attention_items: [...state.items].sort((a, b) => b.score - a.score),
        integrations: state.yandex ? [state.yandex] : [],
        data_origin: "LIVE",
      };
      return json(route, 200, digest);
    }
    if (path === "/api/v1/integrations/yandex/connect" && method === "POST") {
      const headers = request.headers();
      const body = request.postDataJSON() as { email: string; password: string; folder?: string };
      state.connectRequests.push({ body, origin: headers.origin, contentType: headers["content-type"] });
      state.password = body.password;
      state.yandex = {
        integration_id: "44444444-4444-4444-8444-444444444444",
        provider: "yandex_email",
        status: "NOT_CONFIGURED",
        last_sync_at: null,
        detail: "Yandex Mail credentials saved; IMAP verification has not completed.",
        data_origin: "LIVE",
        credentials_configured: true,
      };
      return json(route, 200, { integration: state.yandex });
    }
    if (path === "/api/v1/integrations/yandex/verify" && method === "POST") {
      state.verifyCalls += 1;
      if (state.verifyErrorStatus === 429) {
        return json(route, 429, errorBody("rate_limit_exceeded", "Too many credential verification attempts."));
      }
      if (state.verifyErrorStatus === 502) {
        return json(route, 502, errorBody("http_error", "Mailbox authentication failed."));
      }
      if (state.verifyErrorStatus === 503 || !state.yandex || state.password === null) {
        return json(route, 503, errorBody("service_unavailable", "Mailbox verification failed."));
      }
      state.yandex = {
        ...state.yandex,
        status: "CONNECTED",
        detail: "Yandex Mail credentials verified; no successful sync yet.",
        credentials_configured: true,
      };
      return json(route, 200, { integration: state.yandex });
    }
    if (path === "/api/v1/integrations/yandex/sync" && method === "POST") {
      state.syncCalls += 1;
      if (state.expireOnSync) {
        state.authenticated = false;
        return json(route, 401, errorBody("unauthorized", "Authentication required."));
      }
      if (!state.yandex || state.password === null) {
        return json(route, 503, errorBody("service_unavailable", "Mailbox synchronization failed."));
      }
      if (state.password === WRONG_PASSWORD) {
        return json(route, 502, errorBody("http_error", "Mailbox authentication failed."));
      }
      const index = state.items.length + 1;
      const sourceId = `55555555-5555-4555-8555-55555555555${index}`;
      state.sources.set(sourceId, {
        source_id: sourceId,
        tenant_id: principal.organization_id,
        owner_id: principal.user_id,
        external_id: `42:${16 + index}`,
        source_type: "yandex_email",
        title: `Synthetic invoice approval ${index}`,
        content: "Synthetic mailbox message used only by Playwright mocks.",
        source_timestamp: "2026-12-07T09:30:00Z",
        source_url: null,
        data_origin: "LIVE",
      });
      state.items.push({
        item_id: `66666666-6666-4666-8666-66666666666${index}`,
        tenant_id: principal.organization_id,
        owner_id: principal.user_id,
        source_id: sourceId,
        source_type: "yandex_email",
        source_title: `Synthetic invoice approval ${index}`,
        score: 88,
        summary: `Synthetic invoice approval ${index}`,
        importance_reason: "Synthetic deadline today",
        next_step: "Approve the synthetic invoice",
        source_timestamp: "2026-12-07T09:30:00Z",
        data_origin: "LIVE",
      });
      state.yandex = {
        ...state.yandex,
        status: "CONNECTED",
        last_sync_at: new Date().toISOString(),
        detail: "Yandex Mail synchronized read-only.",
      };
      return json(route, 200, {
        connection_id: state.yandex.integration_id,
        imported_messages: 1,
        analyzed_messages: 1,
        last_uid: 16 + index,
        uid_validity: "42",
      });
    }
    if (path === "/api/v1/integrations/yandex" && method === "DELETE") {
      state.password = null;
      if (state.yandex) {
        state.yandex = {
          ...state.yandex,
          status: "NOT_CONFIGURED",
          last_sync_at: null,
          detail: "Yandex Mail access revoked; credentials deleted.",
          credentials_configured: false,
        };
      }
      return json(route, 204);
    }
    const sourceMatch = path.match(/^\/api\/v1\/sources\/([^/]+)$/);
    if (sourceMatch && method === "GET") {
      const source = state.sources.get(decodeURIComponent(sourceMatch[1]));
      return source ? json(route, 200, source) : json(route, 404, errorBody("not_found", "Source not found."));
    }
    return json(route, 404, errorBody("not_found", "Not found."));
  });
  return state;
}

async function connect(page: Page, password: string) {
  await page.getByLabel("Адрес Яндекс Почты").fill("technical-account@yandex.ru");
  await page.getByLabel("Пароль приложения", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Подключить", exact: true }).click();
  await expect(page.getByText("Учетные данные сохранены, вход еще не проверен")).toBeVisible();
}

async function expectNoSecretInBrowserStorage(page: Page, secret: string) {
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(storage).not.toContain(secret);
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("connect, sync, dashboard update, source without link, revoke", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/");
  await page.getByRole("navigation", { name: "Основная навигация" }).getByRole("link", { name: "Интеграции" }).click();
  await expect(page.getByRole("heading", { name: "Интеграции", level: 1 })).toBeVisible();
  await expect(page.getByText("Фоновая синхронизация")).toBeVisible();
  await expect(page.getByText("Выключена")).toBeVisible();
  await expect(page.getByTestId("yandex-status")).toHaveText("Не подключено");
  await expectNoHorizontalOverflow(page);

  await connect(page, APP_PASSWORD);
  await expect(page.getByTestId("yandex-status")).toHaveText("Ожидает проверки");
  await expect(page.getByLabel("Пароль приложения", { exact: true })).toHaveCount(0);
  expect(state.connectRequests).toHaveLength(1);
  expect(state.connectRequests[0].body).toEqual({
    email: "technical-account@yandex.ru",
    password: APP_PASSWORD,
    folder: "INBOX",
    folders: ["INBOX"],
    initial_days: 7,
  });
  // Same-origin browser POST carries Origin, which the backend CSRF middleware requires.
  expect(state.connectRequests[0].origin).toBe(new URL(page.url()).origin);
  expect(state.connectRequests[0].contentType).toContain("application/json");
  await expectNoSecretInBrowserStorage(page, APP_PASSWORD);

  await page.getByRole("button", { name: "Проверить подключение" }).click();
  await expect(page.getByText("Подключение к Яндекс Почте подтверждено без AI-анализа.")).toBeVisible();
  expect(state.verifyCalls).toBe(1);
  await expect(page.getByTestId("yandex-status")).toHaveText("Подключено");

  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Синхронизация завершена")).toBeVisible();
  await expect(page.getByText("Импортировано писем:")).toContainText("1");
  await expect(page.getByText("Dashboard обновлен: приоритетных событий — 1.")).toBeVisible();
  await expect(page.getByTestId("yandex-status")).toHaveText("Подключено");
  await expectNoHorizontalOverflow(page);

  await page.getByRole("link", { name: "Перейти к приоритетам" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 1" })).toBeVisible();
  await expect(page.getByText("Approve the synthetic invoice")).toBeVisible();

  // Manual sync from the Dashboard reloads the digest in place.
  await page.getByRole("button", { name: "Синхронизировать", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 2" })).toBeVisible();
  expect(state.syncCalls).toBe(2);

  await page.getByRole("link", { name: "Открыть источник" }).first().click();
  await expect(page.getByRole("heading", { name: /Synthetic invoice approval/, level: 1 })).toBeVisible();
  await expect(page.getByText("Synthetic mailbox message used only by Playwright mocks.")).toBeVisible();
  await expect(page.getByText("Ссылка на оригинал недоступна")).toBeVisible();
  await expect(page.getByRole("link", { name: /Открыть оригинал/ })).toHaveCount(0);
  await expectNoHorizontalOverflow(page);

  await page.getByRole("navigation", { name: "Основная навигация" }).getByRole("link", { name: "Интеграции" }).click();
  await page.getByRole("button", { name: "Отключить", exact: true }).click();
  await expect(page.getByRole("group", { name: "Отключить Яндекс Почту?" })).toBeFocused();
  await page.getByRole("button", { name: "Да, отключить", exact: true }).click();
  await expect(page.getByText("Яндекс Почта отключена")).toBeVisible();
  await expect(page.getByTestId("yandex-status")).toHaveText("Отключено");
  await expect(page.getByRole("button", { name: "Подключить", exact: true })).toBeVisible();
  expect(state.password).toBeNull();
  await expectNoSecretInBrowserStorage(page, APP_PASSWORD);
});

test("invalid application password surfaces IMAP authentication failure", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/integrations");
  await connect(page, WRONG_PASSWORD);
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Синхронизация не выполнена");
  await expect(alert).toContainText("Яндекс отклонил вход по IMAP");
  await expect(alert).toContainText("e2e-http_error");
  await expect(page.getByTestId("yandex-status")).toHaveText("Ожидает проверки");
  expect(state.items).toHaveLength(0);

  await page.getByRole("button", { name: "Обновить пароль приложения" }).click();
  await expect(page.getByRole("button", { name: "Сохранить новый пароль" })).toBeVisible();
  await expectNoHorizontalOverflow(page);
});

test("expired session during sync returns to login", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/integrations");
  await connect(page, APP_PASSWORD);
  state.expireOnSync = true;
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByRole("heading", { name: "Вход в рабочее пространство" })).toBeVisible();
  await expectNoSecretInBrowserStorage(page, APP_PASSWORD);
});


test("verification rate limit does not start sync or AI analysis", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/integrations");
  await connect(page, APP_PASSWORD);
  state.verifyErrorStatus = 429;

  await page.getByRole("button", { name: "Проверить подключение" }).click();

  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Не удалось проверить подключение");
  await expect(alert).toContainText("Слишком много запросов");
  expect(state.verifyCalls).toBe(1);
  expect(state.syncCalls).toBe(0);
  expect(state.items).toHaveLength(0);
});

test("verification authentication failure keeps credentials unverified", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/integrations");
  await connect(page, APP_PASSWORD);
  state.verifyErrorStatus = 502;

  await page.getByRole("button", { name: "Проверить подключение" }).click();

  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Яндекс отклонил вход по IMAP");
  await expect(page.getByTestId("yandex-status")).toHaveText("Ожидает проверки");
  expect(state.syncCalls).toBe(0);
  await expectNoSecretInBrowserStorage(page, APP_PASSWORD);
});


test("dashboard groups, searches and filters attention items", async ({ page }) => {
  await mockApi(page);
  await page.goto("/integrations");
  await connect(page, APP_PASSWORD);
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Синхронизация завершена")).toBeVisible();
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Синхронизация завершена")).toBeVisible();

  await page.getByRole("link", { name: "Перейти к приоритетам" }).click();
  await expect(page.getByRole("heading", { name: "Критический · 2" })).toBeVisible();
  await page.getByLabel("Поиск по событиям").fill("approval 2");
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 2" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 1" })).not.toBeVisible();
  await expect(page.getByText("Показано 1 из 2")).toBeVisible();

  await page.getByLabel("Поиск по событиям").clear();
  await page.getByLabel("Приоритет").selectOption("low");
  await expect(page.getByText("Нет событий по выбранным фильтрам")).toBeVisible();
  await page.getByRole("button", { name: "Сбросить фильтры" }).first().click();
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 1" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Synthetic invoice approval 2" })).toBeVisible();
  await expectNoHorizontalOverflow(page);
});
