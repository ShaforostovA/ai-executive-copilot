import { expect, test } from "@playwright/test";
import type { Page, Route } from "@playwright/test";
import type { Digest, Principal } from "../src/types";
import type {
  Delivery,
  NotificationSettings,
  TelegramLinkStatus,
} from "../src/telegram/types";

/*
 * RC5 Telegram linking and notification settings against route-mocked responses that follow
 * docs/TELEGRAM_API_CONTRACT.md. No real Telegram, backend or secrets are involved.
 */

test.use({ serviceWorkers: "block" });

const principal: Principal = {
  user_id: "22222222-2222-4222-8222-222222222222",
  organization_id: "11111111-1111-4111-8111-111111111111",
  organization_slug: "demo",
  email: "demo@example.test",
};
const TOKEN = "E2E_synthetic_link_token_0123456789abcdefgh";

interface State {
  link: TelegramLinkStatus;
  settings: NotificationSettings;
  deliveries: Delivery[];
  messages: Array<{ message_id: number; text: string; sent_at: string }>;
  savedBodies: unknown[];
  mutating: Array<{ method: string; path: string; origin: string | undefined }>;
  tokenStatus: number;
}

const DEFAULT_SETTINGS: NotificationSettings = {
  urgent_enabled: true,
  email_enabled: true,
  meetings_enabled: true,
  deadlines_enabled: true,
  integration_errors_enabled: true,
  morning_digest_enabled: false,
  morning_digest_time: "08:30",
  evening_summary_enabled: false,
  evening_summary_time: "19:00",
  timezone: "Europe/Moscow",
  quiet_hours_enabled: false,
  quiet_start: "22:00",
  quiet_end: "08:00",
  min_score: 60,
  meeting_lead_minutes: 15,
  content_mode: "MINIMAL",
  muted_until: null,
};

function notLinked(transport = "mock"): TelegramLinkStatus {
  return {
    status: "NOT_LINKED", transport, bot_username: "copilot_demo_bot", telegram_username: null,
    telegram_user_hint: null, requested_at: null, pending_expires_at: null, linked_at: null,
  };
}

async function json(route: Route, status: number, body?: unknown) {
  if (status === 204) return route.fulfill({ status });
  return route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
}

function error(code: string, message: string) {
  return { error: { code, message, request_id: `e2e-${code}` } };
}

async function mockApi(page: Page, overrides: Partial<State> = {}): Promise<State> {
  const state: State = {
    link: notLinked(),
    settings: { ...DEFAULT_SETTINGS },
    deliveries: [],
    messages: [],
    savedBodies: [],
    mutating: [],
    tokenStatus: 201,
    ...overrides,
  };
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const method = request.method();
    if (method !== "GET") state.mutating.push({ method, path, origin: request.headers().origin });
    const now = new Date().toISOString();

    if (path === "/api/v1/auth/me") return json(route, 200, principal);
    if (path === "/api/v1/integrations") return json(route, 200, []);
    if (path === "/api/v1/integrations/yandex/scheduler") {
      return json(route, 200, { enabled: false, active: false, interval_seconds: 300, max_concurrent_syncs: 2 });
    }
    if (path === "/api/v1/dashboard") {
      const digest: Digest = {
        digest_id: "33333333-3333-4333-8333-333333333333", generated_at: now,
        attention_items: [], integrations: [], data_origin: "DEMO",
      };
      return json(route, 200, digest);
    }
    if (path === "/api/v1/telegram/link" && method === "GET") return json(route, 200, state.link);
    if (path === "/api/v1/telegram/link-token") {
      if (state.tokenStatus !== 201) {
        return json(route, state.tokenStatus, error("service_unavailable", "Telegram integration is disabled."));
      }
      return json(route, 201, {
        token: TOKEN,
        deep_link: null,
        command: `/start ${TOKEN}`,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
      });
    }
    if (path === "/api/v1/telegram/mock/start") {
      expect(request.postDataJSON()).toMatchObject({ token: TOKEN });
      state.link = {
        ...state.link, status: "PENDING", telegram_username: "demo_user", telegram_user_hint: "•••0001",
        requested_at: now, pending_expires_at: new Date(Date.now() + 600_000).toISOString(),
      };
      return json(route, 200, { reply: "Запрос на подключение получен." });
    }
    if (path === "/api/v1/telegram/link/confirm") {
      if (state.link.status !== "PENDING") return json(route, 409, error("conflict", "No pending Telegram link to confirm."));
      state.link = { ...state.link, status: "ACTIVE", pending_expires_at: null, linked_at: now };
      return json(route, 200, state.link);
    }
    if (path === "/api/v1/telegram/link" && method === "DELETE") {
      state.link = notLinked(state.link.transport);
      return json(route, 204);
    }
    if (path === "/api/v1/telegram/mock/messages") return json(route, 200, state.messages);
    if (path === "/api/v1/notifications/settings" && method === "GET") return json(route, 200, state.settings);
    if (path === "/api/v1/notifications/settings" && method === "PUT") {
      const body = request.postDataJSON();
      state.savedBodies.push(body);
      state.settings = { ...body, muted_until: state.settings.muted_until };
      return json(route, 200, state.settings);
    }
    if (path === "/api/v1/notifications/mute") {
      state.settings = {
        ...state.settings,
        muted_until: method === "DELETE" ? null : new Date(Date.now() + 3_600_000).toISOString(),
      };
      return json(route, 200, state.settings);
    }
    if (path === "/api/v1/notifications/capabilities") {
      return json(route, 200, {
        timezones: [
          { id: "Europe/Moscow", label: "Москва (UTC+3)" },
          { id: "Asia/Yekaterinburg", label: "Екатеринбург (UTC+5)" },
        ],
        categories: [
          { category: "URGENT_EMAIL", available: true, reason: null },
          { category: "MEETING", available: false, reason: "Календарь RC4 еще не объединен с уведомлениями RC5." },
          { category: "DEADLINE", available: false, reason: "Яндекс Календарь не подключен." },
        ],
        test_delivery: true,
      });
    }
    if (path === "/api/v1/notifications/deliveries") return json(route, 200, state.deliveries);
    if (path === "/api/v1/notifications/test") {
      if (state.link.status !== "ACTIVE") return json(route, 409, error("conflict", "Telegram is not linked."));
      state.deliveries = [{
        notification_id: `n-${state.deliveries.length + 1}`, category: "TEST", status: "SENT", attempts: 1,
        created_at: now, sent_at: now, next_attempt_at: null, last_error: null,
      }, ...state.deliveries];
      state.messages = [{ message_id: state.messages.length + 1, text: "✅ <b>Тестовое уведомление AI Executive Co-pilot</b>", sent_at: now }, ...state.messages];
      return json(route, 202, { notification_id: state.deliveries[0].notification_id, status: "SENT" });
    }
    return json(route, 404, error("not_found", "Not found."));
  });
  return state;
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("link Telegram in demo mode, confirm, send a test and unlink", async ({ page }) => {
  const state = await mockApi(page);
  await page.goto("/integrations");
  const card = page.getByRole("article", { name: "Telegram" });
  await expect(card.getByTestId("telegram-status")).toHaveText("Не подключено");
  await card.getByRole("button", { name: "Подключить Telegram" }).click();
  await expect(card.getByTestId("telegram-command")).toHaveText(`/start ${TOKEN}`);
  await expect(card.getByText("Демо-режим: реальный Telegram не используется")).toBeVisible();
  await expectNoHorizontalOverflow(page);

  await card.getByRole("button", { name: "Имитировать /start в Telegram" }).click();
  const confirmation = card.getByRole("group", { name: "Подтвердите подключение Telegram" });
  await expect(confirmation).toContainText("@demo_user (•••0001)");
  await expect(card.getByTestId("telegram-command")).toHaveCount(0);
  await confirmation.getByRole("button", { name: "Подтвердить" }).click();
  await expect(card.getByTestId("telegram-status")).toHaveText("Подключено");

  await card.getByRole("button", { name: "Отправить тестовое уведомление" }).click();
  await expect(card.getByText("Тестовое уведомление: доставлено.")).toBeVisible();
  await expect(card.getByText("✅ Тестовое уведомление AI Executive Co-pilot")).toBeVisible();

  await card.getByRole("button", { name: "Отключить" }).click();
  await card.getByRole("button", { name: "Да, отключить" }).click();
  await expect(card.getByText(/Telegram отключен/)).toBeVisible();
  await expect(card.getByTestId("telegram-status")).toHaveText("Не подключено");

  expect(state.mutating.length).toBeGreaterThan(0);
  for (const request of state.mutating) expect(request.origin).toBe(new URL(page.url()).origin);
  const storage = await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }));
  expect(storage).not.toContain(TOKEN);
});

test("notification settings, mute and delivery history", async ({ page }) => {
  const state = await mockApi(page, {
    link: { ...notLinked(), status: "ACTIVE", telegram_username: "demo_user", telegram_user_hint: "•••0001", linked_at: new Date().toISOString() },
    deliveries: [{
      notification_id: "n-retry", category: "URGENT_EMAIL", status: "RETRY", attempts: 2,
      created_at: new Date().toISOString(), sent_at: null,
      next_attempt_at: new Date(Date.now() + 60_000).toISOString(), last_error: "rate_limited",
    }],
  });
  await page.goto("/");
  await page.getByRole("navigation", { name: "Основная навигация" }).getByRole("link", { name: "Уведомления" }).click();
  await expect(page.getByRole("heading", { name: "Уведомления", level: 1 })).toBeVisible();
  await expect(page.getByText(/Пока недоступно: Календарь RC4 еще не объединен/)).toBeVisible();
  await expect(page.getByRole("table")).toContainText("лимит Telegram, повтор позже");
  await expectNoHorizontalOverflow(page);

  await page.getByLabel("Часовой пояс").selectOption("Asia/Yekaterinburg");
  await page.getByRole("checkbox", { name: "Утренний дайджест" }).check();
  await page.locator("#morning-time").fill("07:45");
  await page.getByRole("radio", { name: /Стандартный/ }).check();
  await page.getByRole("checkbox", { name: /Не присылать уведомления ночью/ }).check();
  await page.getByRole("button", { name: "Сохранить настройки" }).click();
  await expect(page.getByText("Настройки сохранены.")).toBeVisible();
  expect(state.savedBodies.at(-1)).toMatchObject({
    timezone: "Asia/Yekaterinburg",
    morning_digest_enabled: true,
    morning_digest_time: "07:45",
    content_mode: "STANDARD",
    quiet_hours_enabled: true,
  });
  expect(state.savedBodies.at(-1)).not.toHaveProperty("muted_until");

  await page.getByRole("button", { name: "Отключить на 1 час" }).click();
  await expect(page.getByTestId("mute-state")).toContainText("Уведомления отключены до");
  await page.getByRole("button", { name: "Включить уведомления" }).click();
  await expect(page.getByTestId("mute-state")).toHaveText("Уведомления включены.");

  await page.getByRole("button", { name: "Тестовое уведомление" }).click();
  await expect(page.getByRole("table")).toContainText("Тестовое");
  await expectNoHorizontalOverflow(page);
});

test("server errors are shown without breaking the page", async ({ page }) => {
  await mockApi(page, { tokenStatus: 503 });
  await page.goto("/integrations");
  const card = page.getByRole("article", { name: "Telegram" });
  await card.getByRole("button", { name: "Подключить Telegram" }).click();
  const alert = card.getByRole("alert");
  await expect(alert).toContainText("Не удалось создать ссылку подключения");
  await expect(alert).toContainText("e2e-service_unavailable");
  await expect(page.getByRole("heading", { name: "Яндекс Почта" })).toBeVisible();
});
