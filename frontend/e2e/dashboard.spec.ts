import { expect, test } from "@playwright/test";

const email = process.env.E2E_DEMO_EMAIL ?? "demo@example.test";
const password = process.env.E2E_DEMO_PASSWORD ?? "local_demo_password_only";

test("cookie login, dashboard, source and logout", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await expect(page.getByText("DEMO", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Предложенное действие").first()).toBeVisible();
  await page.getByRole("link", { name: "Открыть источник" }).last().click();
  await expect(page.getByRole("heading", { name: "DEMO: Budget approval required" })).toBeVisible();
  await expect(page.getByText(/Synthetic message for local development/)).toBeVisible();
  await page.getByRole("button", { name: "Выйти" }).click();
  await expect(page.getByRole("heading", { name: "Вход в рабочее пространство" })).toBeVisible();
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Вход в рабочее пространство" })).toBeVisible();
});

test("invalid credentials show accessible error", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Пароль").fill("incorrect-synthetic-password");
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("alert")).toContainText("Invalid credentials.");
});


test("real backend with mock providers completes the Yandex vertical slice", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await page.goto("/integrations");
  if (await page.getByRole("button", { name: "Отключить" }).count()) {
    await page.getByRole("button", { name: "Отключить" }).click();
    const revoked = page.waitForResponse((response) =>
      response.url().endsWith("/api/v1/integrations/yandex") && response.request().method() === "DELETE"
    );
    await page.getByRole("button", { name: "Да, отключить" }).click();
    await revoked;
    await page.reload();
  }
  await page.getByLabel("Адрес Яндекс Почты").fill("technical-account@yandex.ru");
  await page.getByLabel("Пароль приложения").fill("synthetic-local-app-password");
  await page.getByRole("button", { name: "Подключить", exact: true }).click();
  await expect(page.getByText("Учетные данные сохранены, вход еще не проверен")).toBeVisible();

  await page.getByRole("button", { name: "Проверить подключение" }).click();
  await expect(page.getByText("Подключение к Яндекс Почте подтверждено без AI-анализа."))
    .toBeVisible();
  await expect(page.getByTestId("yandex-status")).toHaveText("Подключено");

  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Синхронизация завершена")).toBeVisible();
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText("Новых писем нет.")).toBeVisible();

  await page.getByRole("link", { name: "Перейти к приоритетам" }).click();
  await expect(page.getByRole("heading", { name: "Mock invoice approval 1" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Mock invoice approval 2" })).toBeVisible();
  await page.getByRole("link", { name: "Открыть источник" }).first().click();
  await expect(page.getByText("Synthetic local E2E message; no real mailbox is connected."))
    .toBeVisible();
  await expect(page.getByText("Ссылка на оригинал недоступна")).toBeVisible();

  await page.getByRole("navigation", { name: "Основная навигация" })
    .getByRole("link", { name: "Интеграции" }).click();
  await page.getByRole("button", { name: "Отключить" }).click();
  await page.getByRole("button", { name: "Да, отключить" }).click();
  await expect(page.getByText("Яндекс Почта отключена")).toBeVisible();
  await expect(page.getByRole("button", { name: "Подключить", exact: true })).toBeVisible();
});
