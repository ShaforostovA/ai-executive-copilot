import { navigateTo } from "./navigate";
import { expect, test } from "@playwright/test";

/*
 * RC8.2 mock vertical slice in a real browser against a running local stack:
 * FastAPI (COPILOT_TRANSCRIPTION_PROVIDER=mock) + PostgreSQL + `python -m copilot_api.transcription
 * worker` + Vite. Synthetic audio is generated in the test; nothing real is uploaded.
 * Enabled only with E2E_MEETINGS_LIVE=1 (see docs/RC8_LOCAL_DEMO.md).
 */

test.skip(process.env.E2E_MEETINGS_LIVE !== "1", "set E2E_MEETINGS_LIVE=1 with the local RC8 stack running");
test.use({ serviceWorkers: "block" });

function syntheticWav(seconds: number, rate = 8000): Buffer {
  const samples = Math.floor(seconds * rate);
  const buffer = Buffer.alloc(44 + samples * 2);
  buffer.write("RIFF", 0);
  buffer.writeUInt32LE(36 + samples * 2, 4);
  buffer.write("WAVEfmt ", 8);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(rate, 24);
  buffer.writeUInt32LE(rate * 2, 28);
  buffer.writeUInt16LE(2, 32);
  buffer.writeUInt16LE(16, 34);
  buffer.write("data", 36);
  buffer.writeUInt32LE(samples * 2, 40);
  for (let i = 0; i < samples; i += 1) {
    buffer.writeInt16LE(Math.round(6000 * Math.sin((2 * Math.PI * 440 * i) / rate)), 44 + i * 2);
  }
  return buffer;
}

test("upload → queue → worker → minutes → listen to a fragment → delete", async ({ page }) => {
  test.setTimeout(180_000);
  const title = `E2E синтетическая планерка ${Date.now()}`;
  await page.goto("/login");
  await page.getByLabel("Организация").fill(process.env.E2E_ORGANIZATION ?? "demo");
  await page.getByLabel("Email").fill(process.env.E2E_DEMO_EMAIL ?? "demo@example.test");
  await page.getByLabel("Пароль").fill(process.env.E2E_DEMO_PASSWORD ?? "local_demo_password_only");
  await page.getByRole("button", { name: "Войти" }).click();
  await navigateTo(page, "Встречи");
  await expect(page.getByRole("heading", { name: "Стенографист встреч" })).toBeVisible();

  await page.getByLabel("Запись встречи").setInputFiles({ name: "synthetic.wav", mimeType: "audio/wav", buffer: syntheticWav(60) });
  await page.getByLabel("Название").fill(title);
  await page.getByLabel("Хранить 72 часа для прослушивания").check();
  await page.getByLabel(/согласны на ее расшифровку/).check();
  await page.getByRole("button", { name: "Загрузить и расшифровать" }).click();

  await page.getByRole("link", { name: title }).click();
  await expect(page.locator(".meeting-header .meeting-status-chip")).toHaveText("Готово", { timeout: 120_000 });
  await expect(page.getByText("MOCK STT", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Протокол" })).toBeVisible();

  const decision = page.locator(".meeting-item").first();
  await expect(decision.getByText("ИИ")).toBeVisible();
  await decision.getByRole("button", { name: "Подтвердить" }).click();
  await expect(decision.getByText("подтверждено")).toBeVisible();

  const timecode = page.locator(".meeting-item").nth(1).locator(".link-button").first();
  await timecode.click();
  await expect(page.locator(".transcript-list li[aria-current='true']")).toHaveCount(1);
  const position = await page.locator("audio").evaluate((audio: HTMLAudioElement) => audio.currentTime);
  expect(position).toBeGreaterThan(0);

  await navigateTo(page, "Поиск");
  await page.getByLabel("Запрос").fill("Мария медиаплан");
  await page.getByRole("button", { name: "Найти" }).click();
  await expect(page.getByText("meeting_action_item", { exact: false }).first()).toBeVisible();

  await navigateTo(page, "AI-ассистент");
  await page.getByLabel("Ваш вопрос").fill("Кто отвечает за подготовку обновленного медиаплана?");
  await page.getByRole("button", { name: "Спросить" }).click();
  await expect(page.getByText("Ответственный: Мария.", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: title, exact: true }).click();
  await expect(page.getByRole("button", { name: "Удалить встречу" })).toBeVisible();
  await expect(page).toHaveURL(/#item-[\w-]+$/);
  const citedItem = page.locator(".meeting-item[aria-current='true']");
  await expect(citedItem).toHaveAttribute("id", new URL(page.url()).hash.slice(1));
  await expect(citedItem).toContainText(/медиаплан/i);
  await expect(citedItem).toBeFocused();

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "Удалить встречу" }).click();
  await expect(page.getByRole("heading", { name: "Стенографист встреч" })).toBeVisible();
  await expect(page.getByRole("link", { name: title })).toHaveCount(0);
});
