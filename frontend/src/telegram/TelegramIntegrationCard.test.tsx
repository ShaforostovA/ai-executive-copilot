import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import { notificationsApi, telegramApi } from "./api";
import { TelegramIntegrationCard } from "./TelegramIntegrationCard";
import type { TelegramLinkStatus } from "./types";

vi.mock("./api", () => ({
  telegramApi: {
    linkStatus: vi.fn(),
    createLinkToken: vi.fn(),
    confirmLink: vi.fn(),
    rejectLink: vi.fn(),
    unlink: vi.fn(),
    mockStart: vi.fn(),
    mockMessages: vi.fn(),
  },
  notificationsApi: { sendTest: vi.fn() },
}));

const tg = vi.mocked(telegramApi);
const notifications = vi.mocked(notificationsApi);

const base: TelegramLinkStatus = {
  status: "NOT_LINKED",
  transport: "live",
  bot_username: "copilot_bot",
  telegram_username: null,
  telegram_user_hint: null,
  requested_at: null,
  pending_expires_at: null,
  linked_at: null,
};
const pending: TelegramLinkStatus = {
  ...base,
  status: "PENDING",
  telegram_username: "ivan",
  telegram_user_hint: "•••4567",
  requested_at: "2026-12-10T09:00:00Z",
  pending_expires_at: "2026-12-10T09:10:00Z",
};
const active: TelegramLinkStatus = { ...pending, status: "ACTIVE", pending_expires_at: null, linked_at: "2026-12-10T09:01:00Z" };
const token = {
  token: "T".repeat(43),
  deep_link: `https://t.me/copilot_bot?start=${"T".repeat(43)}`,
  command: `/start ${"T".repeat(43)}`,
  expires_at: new Date(Date.now() + 600_000).toISOString(),
};

function renderCard(auth = createAuthValue(), pollIntervalMs = 25) {
  render(<TelegramIntegrationCard pollIntervalMs={pollIntervalMs} />, { wrapper: withAuth(auth, ["/integrations"]) });
  return auth;
}

beforeEach(() => {
  tg.mockMessages.mockResolvedValue([]);
});
afterEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

describe("TelegramIntegrationCard", () => {
  it("does not offer actions when Telegram is disabled on the server", async () => {
    tg.linkStatus.mockResolvedValue({ ...base, transport: "disabled", bot_username: null });
    renderCard();
    expect(await screen.findByTestId("telegram-status")).toHaveTextContent("Не настроено");
    expect(screen.getByText(/не настроен на сервере/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("creates a one-time link, waits for Telegram and confirms the pending account", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockResolvedValueOnce(base).mockResolvedValueOnce(base).mockResolvedValue(pending);
    tg.createLinkToken.mockResolvedValue(token);
    tg.confirmLink.mockResolvedValue(active);
    renderCard();
    await user.click(await screen.findByRole("button", { name: "Подключить Telegram" }));
    const open = screen.getByRole("link", { name: "Открыть бота в Telegram" });
    expect(open).toHaveAttribute("href", token.deep_link);
    expect(open).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByTestId("telegram-command")).toHaveTextContent(token.command);
    expect(screen.getByText(/Ссылка одноразовая/)).toBeInTheDocument();

    const group = await screen.findByRole("group", { name: "Подтвердите подключение Telegram" });
    expect(group).toHaveTextContent("@ivan (•••4567)");
    expect(screen.queryByTestId("telegram-command")).not.toBeInTheDocument();
    await user.click(within(group).getByRole("button", { name: "Подтвердить" }));
    expect(await screen.findByTestId("telegram-status")).toHaveTextContent("Подключено");
    expect(screen.getByText(/Telegram подключен/)).toBeInTheDocument();
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain(token.token);
  });

  it("rejects a pending request", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockResolvedValue(pending);
    tg.rejectLink.mockResolvedValue(base);
    renderCard();
    await user.click(await screen.findByRole("button", { name: "Отклонить" }));
    expect(await screen.findByText(/Запрос отклонен/)).toBeInTheDocument();
    expect(screen.getByTestId("telegram-status")).toHaveTextContent("Не подключено");
  });

  it("explains an expired confirmation", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockResolvedValue(pending);
    tg.confirmLink.mockRejectedValue(new ApiError("No pending Telegram link to confirm.", 409, "conflict", "req-409"));
    renderCard();
    await user.click(await screen.findByRole("button", { name: "Подтвердить" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("не найден или истек");
    expect(alert).toHaveTextContent("req-409");
  });

  it("sends a test notification and unlinks with confirmation", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockResolvedValueOnce(active).mockResolvedValue(base);
    notifications.sendTest.mockResolvedValue({ notification_id: "n1", status: "PENDING" });
    tg.unlink.mockResolvedValue(undefined);
    renderCard();
    await user.click(await screen.findByRole("button", { name: "Отправить тестовое уведомление" }));
    expect(await screen.findByText("Тестовое уведомление: в очереди.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Настройки уведомлений" })).toHaveAttribute("href", "/notifications");

    await user.click(screen.getByRole("button", { name: "Отключить" }));
    const dialog = screen.getByRole("group", { name: "Отключить Telegram?" });
    await user.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(tg.unlink).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Отключить" }));
    await user.click(screen.getByRole("button", { name: "Да, отключить" }));
    expect(await screen.findByText(/Telegram отключен/)).toBeInTheDocument();
    expect(tg.unlink).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Подключить Telegram" })).toBeInTheDocument();
  });

  it("simulates /start and shows mock bot messages in demo mode", async () => {
    const user = userEvent.setup();
    const mock = { ...base, transport: "mock" };
    tg.linkStatus.mockResolvedValueOnce(mock).mockResolvedValueOnce({ ...pending, transport: "mock" })
      .mockResolvedValue({ ...active, transport: "mock" });
    tg.createLinkToken.mockResolvedValue({ ...token, deep_link: null });
    tg.mockStart.mockResolvedValue({ reply: "Запрос на подключение получен." });
    tg.confirmLink.mockResolvedValue({ ...active, transport: "mock" });
    tg.mockMessages.mockResolvedValue([{ message_id: 1, text: "<b>Тестовое</b> &amp; ok", sent_at: "2026-12-10T09:05:00Z" }]);
    notifications.sendTest.mockResolvedValue({ notification_id: "n1", status: "SENT" });
    renderCard(createAuthValue(), 60_000);
    await user.click(await screen.findByRole("button", { name: "Подключить Telegram" }));
    expect(screen.queryByRole("link", { name: "Открыть бота в Telegram" })).not.toBeInTheDocument();
    expect(screen.getByText("Демо-режим: реальный Telegram не используется")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Имитировать /start в Telegram" }));
    expect(tg.mockStart).toHaveBeenCalledWith(token.token);
    await user.click(await screen.findByRole("button", { name: "Подтвердить" }));
    await user.click(await screen.findByRole("button", { name: "Отправить тестовое уведомление" }));
    expect(await screen.findByText("Тестовое уведомление: доставлено.")).toBeInTheDocument();
    expect(await screen.findByText("Тестовое & ok")).toBeInTheDocument();
  });

  it("expires the session on 401 and retries load errors inline", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockRejectedValueOnce(new ApiError("Authentication required.", 401, "unauthorized"));
    const auth = renderCard();
    await waitFor(() => expect(auth.expireSession).toHaveBeenCalled());

    tg.linkStatus.mockRejectedValueOnce(new ApiError("Internal server error.", 500, "internal_error", "req-tg"))
      .mockResolvedValue(base);
    renderCard();
    const inline = await screen.findByTestId("telegram-load-error");
    expect(inline).toHaveTextContent("req-tg");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(within(inline).getByRole("button", { name: "Повторить" }));
    expect(await screen.findByRole("button", { name: "Подключить Telegram" })).toBeInTheDocument();
  });

  it("stops waiting when the one-time link expires", async () => {
    const user = userEvent.setup();
    tg.linkStatus.mockResolvedValue(base);
    tg.createLinkToken.mockResolvedValue({ ...token, expires_at: new Date(Date.now() + 30).toISOString() });
    renderCard();
    await user.click(await screen.findByRole("button", { name: "Подключить Telegram" }));
    expect(await screen.findByText("Срок действия ссылки истек. Создайте новую.")).toBeInTheDocument();
    await act(async () => undefined);
    expect(screen.queryByTestId("telegram-command")).not.toBeInTheDocument();
  });
});
