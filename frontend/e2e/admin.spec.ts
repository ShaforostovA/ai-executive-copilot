import { expect, test } from "@playwright/test";

test("system administrator can resume and finish setup", async ({ page, baseURL }) => {
  test.skip(process.env.E2E_LITE_ADMIN !== "1", "Requires disposable managed API");
  expect(new URL(baseURL!).hostname).toBe("127.0.0.1");
  await page.goto("/login");
  await page.getByLabel("Email").fill("admin@example.test");
  await page.getByLabel("Пароль").fill(process.env.E2E_DEMO_PASSWORD!);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByText("Шаг 1 из 11", { exact: true })).toBeVisible();
  for (let i = 1; i < 11; i++) {
    await page.getByRole("button", { name: "Далее", exact: true }).click();
    await expect(page.getByText("Шаг " + (i + 1) + " из 11", { exact: true })).toBeVisible();
    if (i === 2) {
      await page.reload();
      await expect(page.getByText("Шаг 3 из 11", { exact: true })).toBeVisible();
    }
  }
  await page.getByRole("button", { name: "Завершить", exact: true }).click();
  await expect(page.getByLabel("Начало дня")).toBeVisible();
  for (const tab of ["users", "resources", "ai", "jobs", "modules", "storage", "security", "log"]) {
    await page.goto("/settings?tab=" + tab);
    await expect(page.locator(".setup-layout")).toBeVisible();
    for (const width of [375, 390, 768, 1024, 1366, 1440, 1920]) {
      await page.setViewportSize({ width, height: 844 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), tab).toBeLessThanOrEqual(1);
    }
  }
  await page.goto("/settings?tab=general");
  await page.getByText("Открыть мастер настройки").click();
  await expect(page.getByText("Шаг 1 из 11", { exact: true })).toBeVisible();
});
