import type { Page } from "@playwright/test";

export async function navigateTo(page: Page, name: string) {
  const nav = page.getByRole("navigation", { name: "Основная навигация" });
  await nav.waitFor();
  const select = nav.getByRole("combobox", { name: "Перейти в раздел" });
  if (await select.isVisible()) await select.selectOption({ label: name });
  else await nav.getByRole("link", { name, exact: true }).click();
}
