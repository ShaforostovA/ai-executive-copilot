import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { IntegrationStatus } from "../types";
import { YandexCalendarIntegration } from "./YandexCalendarIntegration";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      connectCalendar: vi.fn(),
      verifyCalendar: vi.fn(),
      calendars: vi.fn(),
      selectCalendars: vi.fn(),
      syncCalendar: vi.fn(),
      revokeCalendar: vi.fn(),
      calendarScheduler: vi.fn(),
    },
  };
});

const mocked = vi.mocked(api);
const integration: IntegrationStatus = {
  integration_id: "calendar-connection",
  provider: "yandex_calendar",
  status: "CONNECTED",
  last_sync_at: null,
  detail: "Synthetic calendar verified",
  data_origin: "DEMO",
  credentials_configured: true,
};
const calendar = { calendar_id: "cal-work", name: "DEMO: Рабочий", color: null, selected: false };

afterEach(() => vi.clearAllMocks());

describe("YandexCalendarIntegration", () => {
  it("connects, verifies, selects and syncs without browser secret persistence", async () => {
    const user = userEvent.setup();
    mocked.calendarScheduler.mockResolvedValue({ enabled: false, active: false, interval_seconds: 300, max_concurrent_syncs: 2 });
    mocked.connectCalendar.mockResolvedValue({
      integration: { ...integration, status: "NOT_CONFIGURED" },
    });
    mocked.verifyCalendar.mockResolvedValue({ integration });
    mocked.calendars.mockResolvedValue({ calendars: [calendar] });
    mocked.selectCalendars.mockResolvedValue({ calendars: [{ ...calendar, selected: true }] });
    mocked.syncCalendar.mockResolvedValue({
      connection_id: "calendar-connection",
      imported_events: 2,
      updated_events: 0,
      deleted_events: 0,
      analyzed_events: 0,
      range_start: "2026-12-10T00:00:00Z",
      range_end: "2027-02-08T00:00:00Z",
    });
    render(<YandexCalendarIntegration />, { wrapper: withAuth(createAuthValue()) });

    await user.type(screen.getByLabelText("Email Яндекс ID"), "calendar@example.test");
    const passwordInput = screen.getByLabelText("Пароль приложения календаря");
    await user.type(passwordInput, "synthetic-calendar-password");
    await user.click(screen.getByRole("button", { name: "Подключить календарь" }));
    await waitFor(() => {
      expect(screen.queryByLabelText("Пароль приложения календаря")).not.toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: "Проверить CalDAV" }));
    await user.click(await screen.findByLabelText("DEMO: Рабочий"));
    await user.click(screen.getByRole("button", { name: "Сохранить выбор" }));
    expect(mocked.selectCalendars).toHaveBeenCalledWith(["cal-work"]);
    await user.click(screen.getByRole("button", { name: "Синхронизировать календарь" }));
    expect(await screen.findByText(/Синхронизация завершена: новых 2/)).toBeInTheDocument();
  });

  it("revokes access after confirmation", async () => {
    const user = userEvent.setup();
    mocked.calendarScheduler.mockResolvedValue({ enabled: false, active: false, interval_seconds: 300, max_concurrent_syncs: 2 });
    mocked.revokeCalendar.mockResolvedValue(undefined);
    render(<YandexCalendarIntegration integration={integration} />, { wrapper: withAuth(createAuthValue()) });

    await user.click(screen.getByRole("button", { name: "Отключить календарь" }));
    await user.click(screen.getByRole("button", { name: "Да, отключить календарь" }));
    expect(mocked.revokeCalendar).toHaveBeenCalledOnce();
    expect(await screen.findByText(/Пароль приложения удален с сервера/)).toBeInTheDocument();
  });
});
