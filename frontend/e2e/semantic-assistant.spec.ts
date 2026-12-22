import { navigateTo } from "./navigate";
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
  await navigateTo(page, "Поиск");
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
  await navigateTo(page, "Поиск");
  await page.getByRole("button", { name: "Обновить индекс" }).click();
  await expect(page.getByRole("status")).toContainText("в индексе:");

  await navigateTo(page, "AI-ассистент");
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
  await expect(previous).toHaveCount(0);
});

test("slow failed request preserves question, blocks double submission and allows retry", async ({ page }) => {
  await login(page);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await navigateTo(page, "AI-ассистент");
  let calls = 0;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  await page.route("**/api/v1/assistant/chat", async (route) => {
    calls += 1;
    if (calls > 1) return route.continue();
    await gate;
    await route.abort("failed");
  });
  const input = page.getByLabel("Ваш вопрос");
  const submit = page.getByRole("button", { name: "Спросить" });
  const question = "Какая погода на Марсе?";
  await input.fill(question);
  await submit.click();
  try {
    await expect(page.getByText("Формируем ответ по источникам…")).toBeVisible();
    await expect(submit).toBeDisabled();
    await submit.evaluate((button: HTMLButtonElement) => button.click());
    await expect.poll(() => calls).toBe(1);
  } finally {
    release();
  }
  await expect(input).toHaveValue(question);
  await expect(submit).toBeEnabled();
  await submit.click();
  await expect(page.getByText("В доступных источниках недостаточно информации для ответа.")).toBeVisible();
  const sent = page.locator(".assistant-message-user .assistant-message-content");
  await expect(sent).toHaveCount(1);
  await expect(sent).toHaveText(question);
  expect(calls).toBe(2);

  await navigateTo(page, "Поиск");
  await page.getByLabel("Запрос").fill("незнакомыйзапрос987654321");
  // The fixture imports mail. Its mock vector scores can also match unrelated words.
  await page.getByLabel("Источник").selectOption("telegram");
  await page.getByRole("button", { name: "Найти" }).click();
  await expect(page.getByRole("heading", { name: /ничего не найдено/ })).toBeVisible();
});
