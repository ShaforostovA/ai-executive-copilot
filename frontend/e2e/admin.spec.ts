import { expect, test } from "@playwright/test";

test("system administrator can resume and finish setup", async ({ page, baseURL }) => {
  test.skip(process.env.E2E_LITE_ADMIN !== "1", "Requires disposable managed API");
  expect(new URL(baseURL!).hostname).toBe("127.0.0.1");
  await page.goto("/login");
  await page.getByLabel("Email").fill("admin@example.test");
  await page.getByLabel("Пароль").fill(process.env.E2E_DEMO_PASSWORD!);
  await page.getByRole("button", { name: "Войти" }).click();
  await expect(page.getByText("Шаг 1 из 11", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Название организации")).toBeVisible();
  await expect(page.getByLabel("Начало дня")).toHaveCount(0);
  for (let i = 1; i < 11; i++) {
    await page.getByRole("button", { name: "Далее", exact: true }).click();
    await expect(page.getByText("Шаг " + (i + 1) + " из 11", { exact: true })).toBeVisible();
    if(i===1){
      await expect(page.getByLabel("Название организации")).toHaveCount(0);
      await page.getByRole("button",{name:"Определить автоматически"}).click();
      const picker=page.getByLabel("Часовой пояс",{exact:true});
      await expect(picker).toHaveValue(await page.evaluate(()=>Intl.DateTimeFormat().resolvedOptions().timeZone));
      const search=page.getByLabel("Поиск по городу, региону или UTC");
      for(const query of ["Kaliningrad","UTC+02:00","Калининград"]){
        await search.fill(query);
        await expect(picker.locator('option[value="Europe/Kaliningrad"]')).toHaveCount(1);
      }
      await page.getByLabel("Часовой пояс",{exact:true}).selectOption("Europe/Kaliningrad");
      await page.getByLabel("Начало дня").fill("08:30");
      await page.getByLabel("Конец дня").fill("08:15");
      await expect(page.getByRole("button",{name:"Далее",exact:true})).toBeDisabled();
      await page.getByLabel("Конец дня").fill("17:30");
      await page.getByLabel("Сб",{exact:true}).check();
      await page.getByRole("button",{name:"Назад",exact:true}).click();
      await expect(page.getByLabel("Название организации")).toBeVisible();
      await page.getByRole("button",{name:"Далее",exact:true}).click();
      await expect(page.getByLabel("Начало дня")).toHaveValue("08:30");
    }
    if (i === 2) {
      await page.reload();
      await expect(page.getByText("Шаг 3 из 11", { exact: true })).toBeVisible();
    }
  }
  await page.getByRole("button", { name: "Завершить", exact: true }).click();
  await expect(page.getByLabel("Начало дня")).toHaveValue("08:30");
  await page.reload();
  await expect(page.getByLabel("Конец дня")).toHaveValue("17:30");
  await expect(page.getByLabel("Сб",{exact:true})).toBeChecked();
  await expect(page.getByLabel("Часовой пояс",{exact:true})).toHaveValue("Europe/Kaliningrad");
  await page.goto("/calendar");
  await page.getByText("Запланировать встречу",{exact:true}).click();
  await expect(page.getByLabel("Часовой пояс встречи")).toHaveValue("Europe/Kaliningrad");
  await expect(page.getByLabel("Начало рабочего дня")).toHaveValue("08:30");
  await expect(page.getByLabel("Сб",{exact:true})).toBeChecked();
  await page.goto("/settings?tab=integrations");
  const services=page.getByRole("combobox",{name:"Сервис",exact:true});
  for(const key of ["mail","calendar","telegram","gigachat","memory","speech","jobs"]){
    await services.selectOption(key);
    await expect(page.getByText(/Проверка настроек ·/).first()).toBeVisible();
    await expect(page.getByRole("switch").first()).toBeVisible();
    await expect(page.locator("main")).not.toContainText("ALLOWED");
    for(const width of [375,1366]){
      await page.setViewportSize({width,height:844});
      expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth),key).toBeLessThanOrEqual(1);
    }
  }
  await page.getByRole("button",{name:"Обновить состояние"}).click();
  await expect(page.getByText("Состояние и ограничения обновлены")).toBeVisible();
  await page.goto("/settings?tab=log");
  await page.getByLabel("Поиск в журнале").fill("мастере");
  await expect(page.getByText("Переход в мастере настройки").first()).toBeVisible();
  await expect(page.locator("main")).not.toContainText("wizard");
  await page.getByRole("combobox",{name:"Результат",exact:true}).selectOption("Ошибка");
  await expect(page.getByText("Совпадений нет")).toBeVisible();
  for (const tab of ["integrations","users", "resources", "ai", "jobs", "modules", "storage", "security", "log"]) {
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
