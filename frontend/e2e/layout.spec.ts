import { expect, test } from "@playwright/test";

test.use({ timezoneId: "Europe/Moscow" });

for (const width of [1920, 1440, 1366, 1024, 824, 768, 390, 375]) {
  test(`stable calendar and notification geometry at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/login");
    await page.getByLabel("Email").fill(process.env.E2E_DEMO_EMAIL ?? "demo@example.test");
    await page.getByLabel("Пароль").fill(process.env.E2E_DEMO_PASSWORD ?? "local_demo_password_only");
    await page.getByRole("button", { name: "Войти" }).click();
    await expect(page.getByRole("heading", { name: "Что требует внимания" })).toBeVisible();
    if (width < 980) {
      await page.getByLabel("Перейти в раздел").selectOption("/notifications");
      await expect(page).toHaveURL(/notifications$/);
    } else await page.goto("/notifications");
    const morning = page.locator("#morning-time");
    await expect(morning).toBeVisible();
    const a = (await morning.boundingBox())!;
    const b = (await page.locator("#evening-time").boundingBox())!;
    for (const k of ["x", "width", "height"] as const) expect(Math.abs(a[k] - b[k])).toBeLessThanOrEqual(1);

    await page.clock.setFixedTime(new Date("2026-12-17T10:00:00Z"));
    let fail = false;
    let wait = false;
    let resume!: () => void;
    const delayed = new Promise<void>((resolve) => { resume = resolve; });
    await page.route("**/calendar/events?*", async (route) => {
      if (wait) await delayed;
      if (fail) return route.fulfill({ status: 503, json: { detail: "Offline" } });
      await route.fulfill({ json: { events: [{
        event_id: "midnight", summary: "Контроль", description: "Контроль",
        start_at: "2026-12-17T21:05:00Z", end_at: "2026-12-17T22:05:00Z",
        time_zone: "UTC", calendar_id: "work", conflict_event_ids: [],
      }] } });
    });
    await page.goto("/calendar");
    const button = (name: string) => page.getByRole("button", { name, exact: true });
    await button("Неделя").click();
    const card = page.getByTestId("calendar-event");
    await expect(card).toContainText("00:05–01:05");
    await expect(page.locator(".calendar-day").filter({ has: card })).toContainText("18");
    const bounds = () => page.locator(".calendar-page,.calendar-navigation button").evaluateAll((els) =>
      els.flatMap((e) => { const r = e.getBoundingClientRect(); return [r.left, r.right, r.y]; }));
    const baseline = await bounds();
    async function stable() {
      const current = await bounds();
      expect(current.length).toBe(12);
      current.forEach((value, i) => expect(Math.abs(value - baseline[i])).toBeLessThanOrEqual(1));
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    await button("Вперёд").click();
    await expect(page.locator(".calendar-day")).toHaveCount(7);
    await expect(card).toHaveCount(0);
    await stable();
    await button("Назад").click();
    await expect(card).toBeVisible();
    await page.getByRole("searchbox").fill("zzz");
    await expect(button("Сбросить фильтры")).toBeVisible();
    await stable();
    await button("Сбросить фильтры").click();
    wait = true;
    const request = page.waitForRequest("**/calendar/events?*");
    await button("Вперёд").click();
    await request;
    await expect(page.locator(".skeleton")).toBeVisible();
    await stable();
    wait = false;
    await button("Вперёд").click();
    await expect(page.locator(".calendar-period")).toContainText(/28 декабря 2026 г. — 3 января 2027 г./);
    await expect(page.locator(".calendar-day")).toHaveCount(7);
    fail = true;
    await button("Сегодня").click();
    await expect(button("Повторить")).toBeVisible();
    await stable();
    fail = false;
    await button("Повторить").click();
    await expect(card).toBeVisible();
    resume();
    await stable();
    await expect(card).toBeVisible();
    await expect(page.locator(".calendar-week-grid").evaluate((e) => e.scrollWidth > e.clientWidth)).resolves.toBe(true);
  });
}
