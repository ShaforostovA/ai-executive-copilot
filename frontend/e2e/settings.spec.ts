import {test,expect} from "@playwright/test";
import {navigateTo} from "./navigate";

test("settings, profile persistence and responsive navigation",async({page})=>{
  test.setTimeout(120000);
  await page.goto("/login");
  await page.getByLabel("Email").fill(process.env.E2E_DEMO_EMAIL??"demo@example.test");
  await page.getByLabel("Пароль").fill(process.env.E2E_DEMO_PASSWORD??"local_demo_password_only");
  await page.getByRole("button",{name:"Войти"}).click();
  await navigateTo(page,"Настройки");
  await expect(page.getByRole("heading",{name:"Общие настройки"})).toBeVisible();
  const previous = await page.getByLabel("Начало дня").inputValue();
  const next = previous === "08:30" ? "07:15" : "08:30";
  await page.getByLabel("Начало дня").fill(next);
  await page.getByText("Сохранить настройки").click();
  await expect(page.getByText("Изменения сохранены")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Начало дня")).toHaveValue(next);
  await expect(page.getByText("Ресурсы сервера")).toHaveCount(0);
  await page.goto("/calendar");
  await page.getByText("Запланировать встречу",{exact:true}).click();
  await expect(page.getByLabel("Начало рабочего дня")).toHaveValue(next);
  await page.goto("/settings");
  await page.getByLabel("Начало дня").fill(previous);
  await page.getByText("Сохранить настройки").click();
  await expect(page.getByText("Изменения сохранены")).toBeVisible();
  for(const path of ["/","/calendar","/integrations","/meetings","/notifications","/search","/assistant","/settings?tab=modules","/settings?tab=security","/settings?tab=log"]){
    await page.goto(path);
    await expect(page.locator("main")).toBeVisible();
    await expect(page.locator(".app-header")).toBeVisible();
    if(path.startsWith("/settings"))await expect(page.locator(".setup-layout")).toBeVisible();
    for(const width of [375,390,768,1024,1366,1440,1920]){
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>new Promise<void>(resolve=>requestAnimationFrame(()=>resolve())));
      expect(await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth),path+" "+width).toBeLessThanOrEqual(1);
    }
  }
});
