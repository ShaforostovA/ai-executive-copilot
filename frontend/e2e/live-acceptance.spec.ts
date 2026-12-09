import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";

const credentialsPath = resolve(process.cwd(), "../.env.live-acceptance");
const hasLiveCredentials = existsSync(credentialsPath);

test.skip(!hasLiveCredentials, "Live credentials are intentionally not committed");
test.skip(({ isMobile }) => isMobile, "Run once to respect the real completion limit");
test.use({ screenshot: "off", trace: "off" });

function credentials(): Record<string, string> {
  const values: Record<string, string> = {};
  for (const line of readFileSync(credentialsPath, "utf8").replace(/^\uFEFF/, "").split(/\r?\n/)) {
    if (!line || line.startsWith("#")) continue;
    const separator = line.indexOf("=");
    if (separator > 0) values[line.slice(0, separator)] = line.slice(separator + 1);
  }
  return values;
}

async function login(page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill("demo@example.test");
  await page.getByLabel("Пароль").fill("local_demo_password_only");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
}

async function connectIfNeeded(page) {
  await page.goto("/integrations");
  if (await page.getByLabel("Адрес Яндекс Почты").count()) {
    const values = credentials();
    await page.getByLabel("Адрес Яндекс Почты").fill(values.YANDEX_EMAIL);
    await page.getByLabel("Пароль приложения").fill(values.YANDEX_APP_PASSWORD);
    await page.getByRole("button", { name: "Подключить", exact: true }).click();
    await expect(page.getByText("Учетные данные сохранены, вход еще не проверен")).toBeVisible();
  }
}

test("live connect and verify does not consume AI budget", async ({ page }) => {
  await login(page);
  await connectIfNeeded(page);
  await page.getByRole("button", { name: "Проверить подключение" }).click();
  await expect(page.getByText("Подключение к Яндекс Почте подтверждено без AI-анализа."))
    .toBeVisible();
  await expect(page.getByTestId("yandex-status")).toHaveText("Подключено");
  await expect(page.getByText("Последняя синхронизация")).toBeVisible();
});

test("live Yandex sync, analysis, source, filters and idempotent repeat", async ({ page }) => {
  await login(page);
  await connectIfNeeded(page);
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Синхронизация завершена")).toBeVisible();
  await expect(page.getByText("Импортировано писем:")).toContainText("2");
  await expect(page.getByText("Проанализировано AI:")).toContainText("2");

  await page.getByRole("link", { name: "Перейти к приоритетам" }).click();
  await page.getByRole("combobox", { name: "Источник" }).selectOption("yandex_email");
  const cards = page.locator(".attention-card");
  await expect(cards).toHaveCount(2);
  const scores = await cards.locator(".score").allTextContents();
  expect(new Set(scores).size).toBe(2);
  await expect(page.getByText("Предложенное действие").first()).toBeVisible();

  await page.getByLabel("Поиск по событиям").fill("Срочное решение");
  await expect(cards).toHaveCount(1);
  await page.getByLabel("Поиск по событиям").clear();
  await expect(cards).toHaveCount(2);
  await page.getByRole("link", { name: "Открыть источник" }).first().click();
  await expect(page.getByText("Ссылка на оригинал недоступна")).toBeVisible();

  await page.getByRole("navigation", { name: "Основная навигация" })
    .getByRole("link", { name: "Интеграции" }).click();
  await expect(page.getByText("Последняя синхронизация")).toBeVisible();
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Новых писем нет.")).toBeVisible();
  await page.getByRole("link", { name: "Перейти к приоритетам" }).click();
  await expect(page.locator(".attention-card")).toHaveCount(2);
});
