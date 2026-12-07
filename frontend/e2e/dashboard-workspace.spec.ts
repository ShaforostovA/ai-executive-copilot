import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import type { AttentionItem, Digest, IntegrationStatus, SourceDetail } from "../src/types";

/*
 * Dashboard workspace (grouping, search, filters, preview, source analysis, states) against
 * route-mocked responses that follow docs/API_CONTRACT.md. No real backend or private data.
 */

test.use({ serviceWorkers: "block" });

const principal = {
  user_id: "22222222-2222-4222-8222-222222222222",
  organization_id: "11111111-1111-4111-8111-111111111111",
  organization_slug: "demo",
  email: "demo@example.test",
};

const yandex: IntegrationStatus = {
  integration_id: "44444444-4444-4444-8444-444444444444",
  provider: "yandex_email",
  status: "CONNECTED",
  last_sync_at: "2026-12-07T10:00:00Z",
  detail: "Yandex Mail synchronized read-only.",
  data_origin: "LIVE",
};

function entry(index: number, score: number, summary: string, type: string, content: string) {
  const sourceId = `55555555-5555-4555-8555-55555555555${index}`;
  const item: AttentionItem = {
    item_id: `66666666-6666-4666-8666-66666666666${index}`,
    tenant_id: principal.organization_id,
    owner_id: principal.user_id,
    source_id: sourceId,
    score,
    summary,
    importance_reason: `Synthetic reason ${index}`,
    next_step: `Synthetic action ${index}`,
    source_timestamp: "2026-12-07T09:30:00Z",
    data_origin: type === "synthetic" ? "DEMO" : "LIVE",
  };
  const source: SourceDetail = {
    source_id: sourceId,
    tenant_id: principal.organization_id,
    owner_id: principal.user_id,
    external_id: `42:${index}`,
    source_type: type,
    title: `Synthetic subject ${index}`,
    content,
    source_timestamp: "2026-12-07T09:30:00Z",
    source_url: null,
    data_origin: item.data_origin,
  };
  return { item, source };
}

const entries = [
  entry(1, 94, "Approve synthetic invoice", "yandex_email", "Invoice SYN-4512 must be approved today."),
  entry(2, 86, "Board meeting moved", "yandex_email", "The synthetic board meeting starts at 9:00."),
  entry(3, 67, "Client asks for renewal discount", "yandex_email", "Synthetic renewal request."),
  entry(4, 15, "Corporate newsletter", "synthetic", "Synthetic newsletter body."),
];

interface MockOptions {
  items?: AttentionItem[];
  integrations?: IntegrationStatus[];
  /** Mutable switch: dashboard answers 500 while `failing` is true. */
  dashboardFailure?: { failing: boolean };
}

async function mockApi(page: Page, options: MockOptions = {}) {
  let dashboardCalls = 0;
  const sourceRequests: string[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (status: number, body: unknown) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/api/v1/auth/me") return json(200, principal);
    if (path === "/api/v1/integrations") return json(200, options.integrations ?? [yandex]);
    if (path === "/api/v1/dashboard") {
      dashboardCalls += 1;
      if (options.dashboardFailure?.failing) {
        return json(500, { error: { code: "internal_error", message: "Internal server error.", request_id: "e2e-dashboard-500" } });
      }
      const digest: Digest = {
        digest_id: "33333333-3333-4333-8333-333333333333",
        generated_at: "2026-12-07T10:05:00Z",
        attention_items: options.items ?? entries.map((value) => value.item),
        integrations: options.integrations ?? [yandex],
        data_origin: "LIVE",
      };
      return json(200, digest);
    }
    const match = path.match(/^\/api\/v1\/sources\/([^/]+)$/);
    if (match) {
      sourceRequests.push(match[1]);
      const found = entries.find((value) => value.source.source_id === match[1]);
      return found
        ? json(200, found.source)
        : json(404, { error: { code: "not_found", message: "Source not found.", request_id: "e2e-404" } });
    }
    return json(404, { error: { code: "not_found", message: "Not found.", request_id: "e2e-404" } });
  });
  return { sourceRequests, dashboardCalls: () => dashboardCalls };
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow).toBeLessThanOrEqual(0);
}

test("priority groups, search, filters, preview and source analysis", async ({ page }) => {
  const mock = await mockApi(page);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await expect(page.getByText("Всего событий: 4")).toBeVisible();

  const urgent = page.getByRole("region", { name: /^Срочно/ });
  await expect(urgent.getByRole("article")).toHaveCount(2);
  await expect(page.getByRole("region", { name: /^Высокий/ }).getByRole("article")).toHaveCount(1);
  await expect(page.getByRole("region", { name: /^Низкий/ }).getByRole("article")).toHaveCount(1);
  await expect(urgent.getByText("Почему важно").first()).toBeVisible();
  await expect(urgent.getByText("Synthetic action 1")).toBeVisible();
  await expectNoHorizontalOverflow(page);

  const filters = page.getByRole("search", { name: "Поиск и фильтры событий" });
  // Search over the loaded message body.
  await filters.getByLabel("Поиск по событиям").fill("SYN-4512");
  await expect(page.getByText("Найдено событий: 1 из 4")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Approve synthetic invoice" })).toBeVisible();
  await expect(page).toHaveURL(/q=SYN-4512/);

  // No-results state and reset.
  await filters.getByLabel("Поиск по событиям").fill("nothing matches here");
  await expect(page.getByText("Ничего не найдено")).toBeVisible();
  await page.getByRole("button", { name: "Сбросить фильтры" }).last().click();
  await expect(page.getByText("Всего событий: 4")).toBeVisible();

  // Importance and source filters.
  await filters.getByRole("button", { name: /^Высокий/ }).click();
  await expect(page.getByText("Найдено событий: 1 из 4")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Client asks for renewal discount" })).toBeVisible();
  await filters.getByRole("button", { name: /^Высокий/ }).click();
  await filters.getByRole("button", { name: /^Синтетический источник/ }).click();
  await expect(page.getByRole("heading", { name: "Corporate newsletter" })).toBeVisible();
  await expect(page.getByText("Найдено событий: 1 из 4")).toBeVisible();
  await expect(page).toHaveURL(/source=synthetic/);

  // Filters survive reload through the URL.
  await page.reload();
  await expect(page.getByText("Найдено событий: 1 из 4")).toBeVisible();
  await page.getByRole("button", { name: "Сбросить фильтры" }).click();

  // Inline preview of the original message.
  const card = page.getByRole("article", { name: "Approve synthetic invoice" });
  await card.getByRole("button", { name: "Показать сообщение" }).click();
  await expect(card.getByText("Invoice SYN-4512 must be approved today.")).toBeVisible();
  expect(new Set(mock.sourceRequests).size).toBe(4);

  // Full source page keeps the AI analysis and explains the missing link.
  await card.getByRole("link", { name: "Открыть источник" }).click();
  await expect(page.getByRole("heading", { name: "Synthetic subject 1", level: 1 })).toBeVisible();
  const analysis = page.getByRole("complementary", { name: "Анализ AI" });
  await expect(analysis).toContainText("Approve synthetic invoice");
  await expect(analysis).toContainText("Synthetic reason 1");
  await expect(analysis).toContainText("Synthetic action 1");
  await expect(page.getByText("Ссылка на оригинал недоступна")).toBeVisible();
  await expectNoHorizontalOverflow(page);
  await page.getByRole("link", { name: "← Назад к приоритетам" }).click();
  await expect(page.getByText("Всего событий: 4")).toBeVisible();
});

test("collapsing a priority group hides its cards", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  const toggle = page.getByRole("button", { name: "Свернуть группу «Срочно»" });
  await toggle.click();
  await expect(page.getByRole("heading", { name: "Approve synthetic invoice" })).toBeHidden();
  await page.getByRole("button", { name: "Развернуть группу «Срочно»" }).click();
  await expect(page.getByRole("heading", { name: "Approve synthetic invoice" })).toBeVisible();
});

test("empty dashboard without integrations points to connection", async ({ page }) => {
  await mockApi(page, { items: [], integrations: [] });
  await page.goto("/");
  await expect(page.getByText("Срочных событий нет")).toBeVisible();
  await page.getByRole("link", { name: "Подключить Яндекс Почту" }).click();
  await expect(page.getByRole("heading", { name: "Интеграции", level: 1 })).toBeVisible();
});

test("dashboard error shows request id and recovers on retry", async ({ page }) => {
  const dashboardFailure = { failing: true };
  await mockApi(page, { dashboardFailure });
  await page.goto("/");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Internal server error.");
  await expect(alert).toContainText("e2e-dashboard-500");
  dashboardFailure.failing = false;
  await alert.getByRole("button", { name: "Повторить" }).click();
  await expect(page.getByText("Всего событий: 4")).toBeVisible();
});
