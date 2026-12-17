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
  await expect(page.getByRole("heading", { name: "Яндекс Почта" })).toBeVisible();
  if (await page.getByRole("button", { name: "Отключить", exact: true }).count()) {
    await page.getByRole("button", { name: "Отключить", exact: true }).click();
    const revoked = page.waitForResponse((response) =>
      response.url().endsWith("/api/v1/integrations/yandex") && response.request().method() === "DELETE"
    );
    await page.getByRole("button", { name: "Да, отключить", exact: true }).click();
    await revoked;
    await page.reload();
  }
  await page.getByLabel("Адрес Яндекс Почты").fill("technical-account@yandex.ru");
  await page.getByLabel("Пароль приложения", { exact: true }).fill("synthetic-local-app-password");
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
  await page.locator(".attention-card")
    .filter({ has: page.getByRole("heading", { name: "Mock invoice approval 1" }) })
    .getByRole("link", { name: "Открыть источник" }).click();
  await expect(page.getByText("Synthetic local E2E message; no real mailbox is connected."))
    .toBeVisible();
  await expect(page.getByText("Ссылка на оригинал недоступна")).toBeVisible();

  await page.getByRole("navigation", { name: "Основная навигация" })
    .getByRole("link", { name: "Интеграции" }).click();
  await page.getByRole("button", { name: "Отключить", exact: true }).click();
  await page.getByRole("button", { name: "Да, отключить", exact: true }).click();
  await expect(page.getByText("Яндекс Почта отключена")).toBeVisible();
  await expect(page.getByRole("button", { name: "Подключить", exact: true })).toBeVisible();
});


test("mock Yandex Calendar connects, syncs and renders conflicts", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
  await page.goto("/integrations");
  await expect(page.getByRole("heading", { name: "Яндекс Календарь" })).toBeVisible();
  if (await page.getByRole("button", { name: "Отключить календарь" }).count()) {
    await page.getByRole("button", { name: "Отключить календарь" }).click();
    await page.getByRole("button", { name: "Да, отключить календарь" }).click();
    await expect(page.getByText("Яндекс Календарь отключен. Пароль приложения удален с сервера."))
      .toBeVisible();
  }
  await page.getByLabel("Email Яндекс ID").fill("calendar@example.test");
  await page.getByLabel("Пароль приложения календаря").fill("synthetic-calendar-app-password");
  await page.getByRole("button", { name: "Подключить календарь" }).click();
  await expect(page.getByText("Учетные данные календаря сохранены. Проверка CalDAV еще не выполнялась."))
    .toBeVisible();
  await page.getByRole("button", { name: "Проверить CalDAV" }).click();
  await expect(page.getByText("Подключение к Яндекс Календарю подтверждено без AI-анализа."))
    .toBeVisible();
  await page.getByLabel("DEMO: Рабочий календарь").check();
  await page.getByRole("button", { name: "Сохранить выбор" }).click();
  await page.getByRole("button", { name: "Синхронизировать календарь" }).click();
  await expect(page.getByText(/Синхронизация завершена: новых/)).toBeVisible();
  await page.getByRole("link", { name: "Открыть календарь" }).click();
  // Mock events are relative to UTC and can cross the local midnight boundary.
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.getByRole("button", { name: "Вперёд" }).click();
    try {
      await expect(page.getByRole("heading", { name: "DEMO: Стратегическая сессия" })).toBeVisible();
      break;
    } catch (error) {
      if (attempt === 1) throw error;
    }
  }
  await expect(page.getByRole("heading", { name: "DEMO: Стратегическая сессия" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "DEMO: Пересекающееся ревью" })).toBeVisible();
  await expect(page.getByText(/Конфликт расписания/).first()).toBeVisible();
  await page.getByLabel("Поиск по событиям").fill("Стратегическая");
  await expect(page.getByTestId("calendar-event")).toHaveCount(1);
  await page.getByRole("button", { name: "Подробнее" }).click();
  await expect(page.getByText("Synthetic quarterly strategy discussion; no real calendar is connected."))
    .toBeVisible();
  await page.getByRole("button", { name: "Неделя" }).click();
  await expect(page.getByRole("button", { name: "Неделя" })).toHaveAttribute("aria-pressed", "true");
});
