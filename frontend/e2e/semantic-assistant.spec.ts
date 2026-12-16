import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

const email = process.env.E2E_DEMO_EMAIL ?? "demo@example.test";
const password = process.env.E2E_DEMO_PASSWORD ?? "local_demo_password_only";

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
}

async function syncMockMail(page: Page) {
  await page.goto("/integrations");
  await expect(page.getByRole("heading", { name: "Яндекс Почта" })).toBeVisible();
  if (await page.getByRole("button", { name: "Подключить", exact: true }).count()) {
    await page.getByLabel("Адрес Яндекс Почты").fill("technical-account@yandex.ru");
    await page.getByLabel("Пароль приложения", { exact: true }).fill("synthetic-local-app-password");
    await page.getByRole("button", { name: "Подключить", exact: true }).click();
    await expect(page.getByText("Учетные данные сохранены, вход еще не проверен")).toBeVisible();
  }
  if (await page.getByRole("button", { name: "Проверить подключение" }).count()) {
    await page.getByRole("button", { name: "Проверить подключение" }).click();
    await expect(page.getByTestId("yandex-status")).toHaveText("Подключено");
  }
  await page.getByRole("button", { name: "Синхронизировать сейчас" }).click();
  await expect(page.getByText(/Синхронизация завершена|Новых писем нет/).first()).toBeVisible();
}

test("semantic search indexes and opens fresh PostgreSQL sources", async ({ page }) => {
  await login(page);
  await syncMockMail(page);
  await page.getByRole("link", { name: "Поиск", exact: true }).click();
  await page.getByRole("button", { name: "Обновить индекс" }).click();
  await expect(page.getByRole("status")).toContainText("в индексе:");
  await page.getByLabel("Запрос").fill("invoice approval");
  await page.getByLabel("Источник").selectOption("yandex_email");
  await page.getByRole("button", { name: "Найти" }).click();
  await expect(page.getByRole("heading", { name: /Mock invoice approval/ }).first()).toBeVisible();
  await page.getByRole("link", { name: "Открыть источник" }).first().click();
  await expect(page.getByText(/Synthetic local E2E message/).first()).toBeVisible();
});

test("AI assistant answers with citations, supports follow-up and abstains", async ({ page }) => {
  await login(page);
  await syncMockMail(page);
  await page.getByRole("link", { name: "Поиск", exact: true }).click();
  await page.getByRole("button", { name: "Обновить индекс" }).click();
  await expect(page.getByRole("status")).toContainText("в индексе:");

  await page.getByRole("link", { name: "AI-ассистент", exact: true }).click();
  await page.getByRole("button", { name: "Какие письма сегодня требуют моего внимания?" }).click();
  await page.getByRole("button", { name: "Спросить" }).click();
  await expect(page.getByText(/Mock invoice approval/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Источники" }).first()).toBeVisible();
  await expect(page.getByText(/История диалога сохраняется в PostgreSQL/)).toBeVisible();

  await page.getByLabel("Ваш вопрос").fill("А какой срок?");
  await page.getByRole("button", { name: "Спросить" }).click();
  await expect(page.getByText("А какой срок?", { exact: true })).toBeVisible();
  await expect(page.locator(".assistant-message-assistant")).toHaveCount(2);

  await page.getByLabel("Ваш вопрос").fill("Какая погода будет в Сочи?");
  await page.getByRole("button", { name: "Спросить" }).click();
  await expect(page.getByText("В доступных источниках недостаточно информации для ответа.")).toBeVisible();

  await page.reload();
  const previous = page.getByLabel("Предыдущие диалоги")
    .getByRole("button", { name: "Какие письма сегодня требуют моего внимания?", exact: true });
  await expect(previous).toBeVisible();
  await previous.click();
  await expect(page.getByText(/Mock invoice approval/).first()).toBeVisible();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", {
    name: "Удалить диалог Какие письма сегодня требуют моего внимания?",
    exact: true,
  }).click();
  await expect(page.getByText("Сохраненных диалогов пока нет.")).toBeVisible();
});
