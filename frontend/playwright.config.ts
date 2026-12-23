import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.COPILOT_E2E_PORT ?? 5173);
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("Invalid E2E port");
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://127.0.0.1:" + port,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "chromium-desktop",
      use: { ...devices["Desktop Chrome"] },
    },
    {
      name: "chromium-mobile",
      use: {
        ...devices["Pixel 7"],
        viewport: { width: 390, height: 844 },
      },
    },
  ],
  webServer: process.env.COPILOT_E2E_EXTERNAL === "1" ? undefined : {
    command: "npm run dev -- --host 127.0.0.1 --strictPort --port " + port,
    url: "http://127.0.0.1:" + port,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
