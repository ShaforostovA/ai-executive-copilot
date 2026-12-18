import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { IntegrationStatus } from "../types";
import { YandexConnectForm } from "./YandexConnectForm";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, api: { ...actual.api, folders: vi.fn().mockResolvedValue(["INBOX"]), connectYandex: vi.fn() } };
});

const connectMock = vi.mocked(api.connectYandex);
const integration: IntegrationStatus = {
  integration_id: "connection-1",
  provider: "yandex_email",
  status: "NOT_CONFIGURED",
  last_sync_at: null,
  detail: "Yandex Mail configured; first sync has not completed.",
  data_origin: "LIVE",
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

afterEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

async function fill(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("Адрес Яндекс Почты"), "  user@yandex.ru ");
  await user.type(screen.getByLabelText("Пароль приложения"), "synthetic-app-password");
}

describe("YandexConnectForm", () => {
  it("submits email, application password and INBOX, then clears the secret", async () => {
    const user = userEvent.setup();
    const onConnected = vi.fn();
    connectMock.mockResolvedValue({ integration });
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    render(<YandexConnectForm mode="connect" onConnected={onConnected} />, { wrapper: withAuth(createAuthValue()) });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Подключить" }));
    expect(connectMock).toHaveBeenCalledWith({ email: "user@yandex.ru", password: "synthetic-app-password", folder: "INBOX", folders: ["INBOX"], initial_days: 7 });
    await waitFor(() => expect(onConnected).toHaveBeenCalledWith(integration));
    expect(screen.getByLabelText("Пароль приложения")).toHaveValue("");
    expect(setItem).not.toHaveBeenCalled();
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain("synthetic-app-password");
    setItem.mockRestore();
  });

  it("uses a password input without browser autofill", () => {
    render(<YandexConnectForm mode="connect" onConnected={vi.fn()} />, { wrapper: withAuth(createAuthValue()) });
    const input = screen.getByLabelText("Пароль приложения");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "off");
    expect(input).toBeRequired();
  });

  it("prevents double submit while the request is pending", async () => {
    const user = userEvent.setup();
    const pending = deferred<{ integration: IntegrationStatus }>();
    connectMock.mockReturnValue(pending.promise);
    render(<YandexConnectForm mode="connect" onConnected={vi.fn()} />, { wrapper: withAuth(createAuthValue()) });
    await fill(user);
    const button = screen.getByRole("button", { name: "Подключить" });
    await user.click(button);
    expect(screen.getByRole("button", { name: "Сохраняем…" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Сохраняем…" }));
    expect(connectMock).toHaveBeenCalledTimes(1);
    pending.resolve({ integration });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Сохраняем…" })).not.toBeInTheDocument());
  });

  it("shows field errors for 422 and clears the password", async () => {
    const user = userEvent.setup();
    connectMock.mockRejectedValue(new ApiError("Request validation failed.", 422, "validation_error", "req-422", [
      { field: "body.email", message: "String should have at most 320 characters", type: "string_too_long" },
    ]));
    render(<YandexConnectForm mode="connect" onConnected={vi.fn()} />, { wrapper: withAuth(createAuthValue()) });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Подключить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Проверьте правильность заполнения полей.");
    expect(screen.getByText("String should have at most 320 characters")).toBeInTheDocument();
    expect(screen.getByLabelText("Адрес Яндекс Почты")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Пароль приложения")).toHaveValue("");
    expect(screen.getByText("req-422")).toBeInTheDocument();
  });

  it("explains 400 configuration errors", async () => {
    const user = userEvent.setup();
    connectMock.mockRejectedValue(new ApiError("Yandex Mail configuration is invalid.", 400, "bad_request"));
    render(<YandexConnectForm mode="connect" onConnected={vi.fn()} />, { wrapper: withAuth(createAuthValue()) });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Подключить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не удалось подключить Яндекс Почту");
  });

  it("expires the session on 401", async () => {
    const user = userEvent.setup();
    const auth = createAuthValue();
    connectMock.mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized"));
    render(<YandexConnectForm mode="connect" onConnected={vi.fn()} />, { wrapper: withAuth(auth) });
    await fill(user);
    await user.click(screen.getByRole("button", { name: "Подключить" }));
    await waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});
