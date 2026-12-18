import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { Digest, IntegrationStatus } from "../types";
import { IntegrationsPage } from "./IntegrationsPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      services: vi.fn(),
      folders: vi.fn(),
      integrations: vi.fn(),
      connectYandex: vi.fn(),
      verifyYandex: vi.fn(),
      yandexScheduler: vi.fn(),
      syncYandex: vi.fn(),
      revokeYandex: vi.fn(),
      dashboard: vi.fn(),
    },
  };
});

const mocked = vi.mocked(api);
const unverified: IntegrationStatus = {
  integration_id: "connection-1",
  provider: "yandex_email",
  status: "NOT_CONFIGURED",
  last_sync_at: null,
  detail: "Yandex Mail configured; first sync has not completed.",
  data_origin: "LIVE",
};
const connected: IntegrationStatus = {
  ...unverified,
  status: "CONNECTED",
  last_sync_at: "2026-12-07T10:00:00Z",
  detail: "Yandex Mail synchronized read-only.",
};
const revoked: IntegrationStatus = {
  ...unverified,
  detail: "Yandex Mail access revoked; credentials deleted.",
};
const digest: Digest = {
  digest_id: "digest-1",
  generated_at: "2026-12-07T10:00:00Z",
  attention_items: [],
  integrations: [connected],
  data_origin: "LIVE",
};

function renderPage(auth = createAuthValue()) {
  render(<IntegrationsPage />, { wrapper: withAuth(auth, ["/integrations"]) });
  return auth;
}

beforeEach(() => {
  mocked.services.mockResolvedValue([]);
  mocked.folders.mockResolvedValue(["INBOX"]);
  mocked.dashboard.mockResolvedValue(digest);
  mocked.yandexScheduler.mockResolvedValue({
    enabled: false,
    active: false,
    interval_seconds: 300,
    max_concurrent_syncs: 2,
  });
});
afterEach(() => vi.clearAllMocks());

describe("IntegrationsPage", () => {
  it("shows the connect form when Yandex Mail is absent", async () => {
    mocked.integrations.mockResolvedValue([]);
    renderPage();
    expect(await screen.findByRole("heading", { name: "Яндекс Почта" })).toBeInTheDocument();
    expect(screen.getByTestId("yandex-status")).toHaveTextContent("Не подключено");
    expect(screen.getByRole("button", { name: "Подключить" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Синхронизировать сейчас" })).not.toBeInTheDocument();
  });

  it("marks a fresh connection as awaiting verification, then syncs and refreshes the dashboard", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValueOnce([]).mockResolvedValue([connected]);
    mocked.connectYandex.mockResolvedValue({ integration: unverified });
    mocked.syncYandex.mockResolvedValue({
      connection_id: "connection-1",
      imported_messages: 3,
      analyzed_messages: 2,
      last_uid: 17,
      uid_validity: "42",
    });
    mocked.dashboard.mockResolvedValue({ ...digest, attention_items: [
      {
        item_id: "a1", tenant_id: "t", owner_id: "o", source_id: "s1", score: 90, summary: "S", importance_reason: "R",
        next_step: "N", source_timestamp: "2026-12-07T09:00:00Z", data_origin: "LIVE",
      },
    ] });
    renderPage();
    await user.type(await screen.findByLabelText("Адрес Яндекс Почты"), "user@yandex.ru");
    await user.type(screen.getByLabelText("Пароль приложения"), "synthetic-app-password");
    await user.click(screen.getByRole("button", { name: "Подключить" }));

    expect(await screen.findByText("Учетные данные сохранены, вход еще не проверен")).toBeInTheDocument();
    expect(screen.getByTestId("yandex-status")).toHaveTextContent("Ожидает проверки");
    expect(screen.queryByLabelText("Пароль приложения")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Синхронизировать сейчас" }));
    expect(await screen.findByText("Синхронизация завершена")).toBeInTheDocument();
    expect(screen.getByText("Импортировано писем:").parentElement).toHaveTextContent("3");
    expect(screen.getByText("Проанализировано AI:").parentElement).toHaveTextContent("2");
    expect(await screen.findByText("Dashboard обновлен: приоритетных событий — 1.")).toBeInTheDocument();
    expect(mocked.dashboard).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByTestId("yandex-status")).toHaveTextContent("Подключено"));
    expect(screen.getByRole("link", { name: "Перейти к приоритетам" })).toHaveAttribute("href", "/");
  });

  it("disables sync while it is running", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([connected]);
    let finish!: () => void;
    mocked.syncYandex.mockReturnValue(new Promise((resolve) => {
      finish = () => resolve({ connection_id: "c", imported_messages: 0, analyzed_messages: 0, last_uid: 0, uid_validity: "1" });
    }));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Синхронизировать сейчас" }));
    const running = screen.getByRole("button", { name: "Синхронизация…" });
    expect(running).toBeDisabled();
    expect(screen.getByRole("button", { name: "Отключить" })).toBeDisabled();
    await user.click(running);
    expect(mocked.syncYandex).toHaveBeenCalledTimes(1);
    finish();
    expect(await screen.findByText("Новых писем нет.")).toBeInTheDocument();
  });

  it("explains IMAP authentication failures (502) without claiming success", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([unverified]);
    mocked.syncYandex.mockRejectedValue(new ApiError("Mailbox authentication failed.", 502, "http_error", "req-502"));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Синхронизировать сейчас" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Синхронизация не выполнена");
    expect(alert).toHaveTextContent("Яндекс отклонил вход по IMAP");
    expect(alert).toHaveTextContent("req-502");
    expect(screen.getByTestId("yandex-status")).toHaveTextContent("Не подтверждено");
    expect(mocked.dashboard).not.toHaveBeenCalled();
  });

  it.each([
    [429, "Analysis request limit exceeded.", "лимит AI-анализа"],
    [500, "Internal server error.", "Внутренняя ошибка сервера"],
    [503, "LIVE AI is disabled.", "AI-анализ на сервере выключен"],
    [503, "Mailbox synchronization failed.", "IMAP недоступен"],
  ])("shows sync error %s %s", async (status, message, expected) => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([connected]);
    mocked.syncYandex.mockRejectedValue(new ApiError(message, status, "x"));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Синхронизировать сейчас" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  });

  it("requires confirmation before revoking and can be cancelled", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValueOnce([connected]).mockResolvedValue([revoked]);
    mocked.revokeYandex.mockResolvedValue(undefined);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Отключить" }));
    const dialog = screen.getByRole("group", { name: "Отключить Яндекс Почту?" });
    expect(dialog).toHaveFocus();
    await user.click(within(dialog).getByRole("button", { name: "Отмена" }));
    expect(mocked.revokeYandex).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Отключить" }));
    await user.click(screen.getByRole("button", { name: "Да, отключить" }));
    expect(await screen.findByText("Яндекс Почта отключена")).toBeInTheDocument();
    expect(mocked.revokeYandex).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("yandex-status")).toHaveTextContent("Отключено");
    expect(screen.queryByRole("button", { name: "Синхронизировать сейчас" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Подключить" })).toBeInTheDocument();
  });

  it("shows revoke errors inside the confirmation", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([connected]);
    mocked.revokeYandex.mockRejectedValue(new ApiError("Credential storage is unavailable.", 503, "service_unavailable"));
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Отключить" }));
    await user.click(screen.getByRole("button", { name: "Да, отключить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Хранилище учетных данных недоступно");
  });

  it("opens the replace-password form for an existing connection", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([connected]);
    renderPage();
    await user.click(await screen.findByRole("button", { name: "Обновить пароль приложения" }));
    expect(screen.getByRole("button", { name: "Сохранить новый пароль" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Отмена" }));
    expect(screen.queryByLabelText("Пароль приложения")).not.toBeInTheDocument();
  });

  it("expires the session when sync returns 401", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([connected]);
    mocked.syncYandex.mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized"));
    const auth = renderPage();
    await user.click(await screen.findByRole("button", { name: "Синхронизировать сейчас" }));
    await waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });

  it("shows load errors with retry", async () => {
    const user = userEvent.setup();
    mocked.integrations
      .mockRejectedValueOnce(new ApiError("Internal server error.", 500, "internal_error", "req-load"))
      .mockResolvedValue([connected]);
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось загрузить интеграции");
    expect(screen.getByRole("heading", { name: "Системные сервисы" })).toBeVisible();
    expect(screen.queryByTestId("yandex-status")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Повторить загрузку подключений Яндекса" }));
    expect(await screen.findByRole("button", { name: "Синхронизировать сейчас" })).toBeInTheDocument();
  });
});


describe("IntegrationsPage lifecycle verification", () => {
  it("verifies IMAP independently of sync and shows the connected server state", async () => {
    const user = userEvent.setup();
    mocked.integrations
      .mockResolvedValueOnce([{ ...unverified, credentials_configured: true }])
      .mockResolvedValue([{ ...connected, credentials_configured: true }]);
    mocked.verifyYandex.mockResolvedValue({
      integration: { ...connected, credentials_configured: true },
    });
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Проверить подключение" }));

    expect(await screen.findByText("Подключение к Яндекс Почте подтверждено без AI-анализа."))
      .toBeInTheDocument();
    expect(mocked.verifyYandex).toHaveBeenCalledTimes(1);
    expect(mocked.syncYandex).not.toHaveBeenCalled();
    expect(mocked.dashboard).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByTestId("yandex-status")).toHaveTextContent("Подключено"));
  });

  it("uses credentials_configured=false to show revoked state without local knowledge", async () => {
    mocked.integrations.mockResolvedValue([{ ...revoked, credentials_configured: false }]);
    renderPage();

    expect(await screen.findByText("Яндекс Почта отключена")).toBeInTheDocument();
    expect(screen.getByTestId("yandex-status")).toHaveTextContent("Отключено");
    expect(screen.queryByRole("button", { name: "Синхронизировать сейчас" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Проверить подключение" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Подключить" })).toBeInTheDocument();
  });

  it.each([
    [429, "Too many credential verification attempts.", "Слишком много запросов"],
    [502, "Mailbox authentication failed.", "Яндекс отклонил вход по IMAP"],
    [503, "Mailbox verification failed.", "Не удалось проверить ящик"],
  ])("shows verification error %s", async (status, message, expected) => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([{ ...unverified, credentials_configured: true }]);
    mocked.verifyYandex.mockRejectedValue(new ApiError(message, status, "x", "req-verify"));
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Проверить подключение" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Не удалось проверить подключение");
    expect(alert).toHaveTextContent(expected);
    expect(alert).toHaveTextContent("req-verify");
    expect(mocked.syncYandex).not.toHaveBeenCalled();
  });

  it("expires the session when verification returns 401", async () => {
    const user = userEvent.setup();
    mocked.integrations.mockResolvedValue([{ ...unverified, credentials_configured: true }]);
    mocked.verifyYandex.mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized"));
    const auth = renderPage();

    await user.click(await screen.findByRole("button", { name: "Проверить подключение" }));

    await waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});


describe("IntegrationsPage scheduler status", () => {
  it("shows when automatic synchronization is active and its interval", async () => {
    mocked.integrations.mockResolvedValue([{ ...connected, credentials_configured: true }]);
    mocked.yandexScheduler.mockResolvedValue({
      enabled: true,
      active: true,
      interval_seconds: 300,
      max_concurrent_syncs: 2,
    });
    renderPage();

    expect(await screen.findByText("Фоновая синхронизация")).toBeInTheDocument();
    expect(screen.getByText("Включена, каждые 300 сек.")).toBeInTheDocument();
  });
});
