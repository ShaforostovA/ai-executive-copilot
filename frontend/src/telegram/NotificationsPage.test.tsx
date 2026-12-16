import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import { notificationsApi, telegramApi } from "./api";
import { NotificationsPage } from "./NotificationsPage";
import type { NotificationSettings } from "./types";

vi.mock("./api", () => ({
  telegramApi: { linkStatus: vi.fn() },
  notificationsApi: {
    settings: vi.fn(),
    saveSettings: vi.fn(),
    mute: vi.fn(),
    unmute: vi.fn(),
    capabilities: vi.fn(),
    deliveries: vi.fn(),
    sendTest: vi.fn(),
  },
}));

const api = vi.mocked(notificationsApi);
const tg = vi.mocked(telegramApi);

const defaults: NotificationSettings = {
  urgent_enabled: true,
  email_enabled: true,
  meetings_enabled: true,
  deadlines_enabled: true,
  integration_errors_enabled: true,
  morning_digest_enabled: false,
  morning_digest_time: "08:30",
  evening_summary_enabled: false,
  evening_summary_time: "19:00",
  timezone: "Europe/Moscow",
  quiet_hours_enabled: false,
  quiet_start: "22:00",
  quiet_end: "08:00",
  min_score: 60,
  meeting_lead_minutes: 15,
  content_mode: "MINIMAL",
  muted_until: null,
};

const linkActive = {
  status: "ACTIVE", transport: "mock", bot_username: null, telegram_username: "ivan",
  telegram_user_hint: "•••4567", requested_at: null, pending_expires_at: null, linked_at: "2026-12-10T09:00:00Z",
};

beforeEach(() => {
  api.settings.mockResolvedValue(defaults);
  api.capabilities.mockResolvedValue({
    timezones: [
      { id: "Europe/Moscow", label: "Москва (UTC+3)" },
      { id: "Asia/Yekaterinburg", label: "Екатеринбург (UTC+5)" },
    ],
    categories: [
      { category: "URGENT_EMAIL", available: true, reason: null },
      { category: "MEETING", available: false, reason: "Календарь RC4 еще не объединен с уведомлениями RC5." },
      { category: "DEADLINE", available: false, reason: "Яндекс Календарь не подключен." },
    ],
    test_delivery: true,
  });
  api.deliveries.mockResolvedValue([
    {
      notification_id: "n1", category: "URGENT_EMAIL", status: "SENT", attempts: 1,
      created_at: "2026-12-10T09:00:00Z", sent_at: "2026-12-10T09:00:02Z", next_attempt_at: null, last_error: null,
    },
    {
      notification_id: "n2", category: "IMPORTANT_EVENT", status: "RETRY", attempts: 2,
      created_at: "2026-12-10T09:05:00Z", sent_at: null, next_attempt_at: "2026-12-10T09:10:00Z", last_error: "rate_limited",
    },
    {
      notification_id: "n3", category: "MEETING", status: "CANCELLED", attempts: 0,
      created_at: "2026-12-10T09:06:00Z", sent_at: null, next_attempt_at: null, last_error: "source_changed",
    },
  ]);
  tg.linkStatus.mockResolvedValue(linkActive);
});
afterEach(() => vi.clearAllMocks());

function renderPage(auth = createAuthValue()) {
  render(<NotificationsPage />, { wrapper: withAuth(auth, ["/notifications"]) });
  return auth;
}

describe("NotificationsPage", () => {
  it("shows settings, honest category availability and delivery history", async () => {
    renderPage();
    expect(await screen.findByRole("heading", { name: "Уведомления", level: 1 })).toBeInTheDocument();
    expect(screen.getByLabelText("Часовой пояс")).toHaveValue("Europe/Moscow");
    expect(screen.getByText(/Пока недоступно: Календарь RC4 еще не объединен/)).toBeInTheDocument();
    expect(screen.getByText(/Пока недоступно: Яндекс Календарь не подключен/)).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText(/событие изменено или отменено/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Минимальный/ })).toBeChecked();
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeDisabled();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Доставлено")).toBeInTheDocument();
    expect(within(table).getByText(/лимит Telegram, повтор позже/)).toBeInTheDocument();
    expect(within(table).getByText(/попыток: 2/)).toBeInTheDocument();
    expect(screen.getByTestId("mute-state")).toHaveTextContent("Уведомления включены.");
  });

  it("saves changed settings", async () => {
    const user = userEvent.setup();
    api.saveSettings.mockImplementation(async (input) => ({ ...input, muted_until: null }));
    renderPage();
    await screen.findByLabelText("Часовой пояс");
    await user.selectOptions(screen.getByLabelText("Часовой пояс"), "Asia/Yekaterinburg");
    await user.click(screen.getByRole("checkbox", { name: "Утренний дайджест" }));
    await user.clear(screen.getByLabelText("Время дайджеста"));
    await user.type(screen.getByLabelText("Время дайджеста"), "07:45");
    await user.click(screen.getByRole("radio", { name: /Стандартный/ }));
    expect(screen.getByText("Есть несохраненные изменения")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Настройки сохранены.")).toBeInTheDocument();
    expect(api.saveSettings).toHaveBeenCalledWith({
      ...Object.fromEntries(Object.entries(defaults).filter(([key]) => key !== "muted_until")),
      timezone: "Asia/Yekaterinburg",
      morning_digest_enabled: true,
      morning_digest_time: "07:45",
      content_mode: "STANDARD",
    });
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeDisabled();
  });

  it("validates the meeting reminder lead time", async () => {
    const user = userEvent.setup();
    api.saveSettings.mockImplementation(async (input) => ({ ...input, muted_until: null }));
    renderPage();
    const lead = await screen.findByLabelText("Напоминать о встрече за, минут");
    expect(lead).toHaveValue(15);
    await user.clear(lead);
    expect(screen.getByRole("alert")).toHaveTextContent("от 5 до 240");
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeDisabled();
    await user.type(lead, "30");
    await user.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Настройки сохранены.")).toBeInTheDocument();
    expect(api.saveSettings).toHaveBeenCalledWith(expect.objectContaining({ meeting_lead_minutes: 30 }));
    await user.click(screen.getByRole("checkbox", { name: /Встречи и конфликты/ }));
    expect(screen.getByLabelText("Напоминать о встрече за, минут")).toBeDisabled();
  });

  it("blocks an empty quiet window and reports validation errors", async () => {
    const user = userEvent.setup();
    api.saveSettings.mockRejectedValue(new ApiError("Request validation failed.", 422, "validation_error", "req-422"));
    renderPage();
    await user.click(await screen.findByRole("checkbox", { name: /Не присылать уведомления ночью/ }));
    await user.clear(screen.getByLabelText("До"));
    await user.type(screen.getByLabelText("До"), "22:00");
    expect(screen.getByRole("alert")).toHaveTextContent("должны отличаться");
    expect(screen.getByRole("button", { name: "Сохранить настройки" })).toBeDisabled();
    await user.clear(screen.getByLabelText("До"));
    await user.type(screen.getByLabelText("До"), "07:00");
    await user.click(screen.getByRole("button", { name: "Сохранить настройки" }));
    expect(await screen.findByText("Проверьте правильность заполнения полей.")).toBeInTheDocument();
  });

  it("mutes and unmutes notifications", async () => {
    const user = userEvent.setup();
    const until = new Date(Date.now() + 3_600_000).toISOString();
    api.mute.mockResolvedValue({ ...defaults, muted_until: until });
    api.unmute.mockResolvedValue(defaults);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Отключить на 1 час" }));
    expect(api.mute).toHaveBeenCalledWith(60);
    expect(await screen.findByTestId("mute-state")).toHaveTextContent("Уведомления отключены до");
    await user.click(screen.getByRole("button", { name: "Включить уведомления" }));
    expect(await screen.findByText("Уведомления снова включены.")).toBeInTheDocument();
    expect(screen.getByTestId("mute-state")).toHaveTextContent("Уведомления включены.");
  });

  it("sends a test notification and refreshes history", async () => {
    const user = userEvent.setup();
    api.sendTest.mockResolvedValue({ notification_id: "n3", status: "SENT" });
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Тестовое уведомление" }));
    expect(await screen.findByText("Тестовое уведомление: доставлено.")).toBeInTheDocument();
    expect(api.deliveries).toHaveBeenCalledTimes(2);
  });

  it("warns when Telegram is not linked and hides test delivery", async () => {
    tg.linkStatus.mockResolvedValue({ ...linkActive, status: "NOT_LINKED" });
    api.deliveries.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByRole("link", { name: "Подключить Telegram" })).toHaveAttribute("href", "/integrations");
    expect(screen.queryByRole("button", { name: "Тестовое уведомление" })).not.toBeInTheDocument();
    expect(screen.getByText("Уведомлений пока не было.")).toBeInTheDocument();
  });

  it("shows load errors and expires sessions", async () => {
    api.settings.mockRejectedValueOnce(new ApiError("Internal server error.", 500, "internal_error", "req-500"));
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("req-500");
    api.settings.mockRejectedValueOnce(new ApiError("Authentication required.", 401, "unauthorized"));
    const auth = createAuthValue();
    render(<NotificationsPage />, { wrapper: withAuth(auth, ["/notifications"]) });
    await waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});
