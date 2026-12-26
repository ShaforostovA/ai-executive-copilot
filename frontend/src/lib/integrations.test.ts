import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { describeOperationError, integrationStatusLabel, providerLabel } from "./integrations";

describe("integration labels", () => {
  it("does not present an unverified Yandex connection as connected", () => {
    expect(integrationStatusLabel({ provider: "yandex_email", status: "NOT_CONFIGURED" })).toBe("Не подтверждено");
    expect(integrationStatusLabel({ provider: "yandex_email", status: "CONNECTED" })).toBe("Подключено");
    expect(integrationStatusLabel({ provider: "email", status: "NOT_CONFIGURED" })).toBe("Не подключено");
    expect(integrationStatusLabel({
      provider: "yandex_email",
      status: "NOT_CONFIGURED",
      credentials_configured: false,
    })).toBe("Не подключено");
    expect(integrationStatusLabel({
      provider: "yandex_email",
      status: "NOT_CONFIGURED",
      credentials_configured: true,
    })).toBe("Ожидает проверки");
  });

  it("maps provider names and keeps unknown ones", () => {
    expect(providerLabel("yandex_email")).toBe("Яндекс Почта");
    expect(providerLabel("calendar")).toBe("calendar");
  });
});

describe("describeOperationError", () => {
  const cases: Array<[string, ApiError, RegExp]> = [
    ["400 connect", new ApiError("Yandex Mail configuration is invalid.", 400, "bad_request"), /INBOX/],
    ["403 module",new ApiError("Проверьте модуль",403,"module_disabled"),/Проверьте модуль/],
    ["403 csrf", new ApiError("CSRF", 403, "csrf_rejected"), /подделки запросов/],
    ["403 forbidden", new ApiError("Forbidden", 403, "forbidden"), /Недостаточно прав/],
    ["429", new ApiError("Analysis request limit exceeded.", 429, "rate_limit_exceeded"), /лимит AI-анализа/],
    ["500", new ApiError("Internal server error.", 500, "internal_error"), /код запроса/],
    ["502", new ApiError("Mailbox authentication failed.", 502, "http_error"), /пароль приложения/],
    ["503 mailbox", new ApiError("Mailbox synchronization failed.", 503, "service_unavailable"), /IMAP недоступен/],
    ["503 ai disabled", new ApiError("LIVE AI is disabled.", 503, "service_unavailable"), /AI-анализ на сервере выключен/],
    ["503 provider", new ApiError("Analysis provider could not produce a validated result.", 503, "service_unavailable"), /AI-провайдер/],
    ["503 unknown", new ApiError("Something else.", 503, "service_unavailable"), /временно недоступен/],
    ["network", new ApiError("Нет соединения с сервером.", 0, "network_error"), /Нет соединения/],
  ];

  it.each(cases)("maps %s", (_name, error, expected) => {
    const operation = error.status === 400 ? "connect" : "sync";
    const view = describeOperationError(operation, error);
    expect(view.message).toMatch(expected);
    expect(view.sessionExpired).toBe(false);
  });

  it("flags expired sessions", () => {
    expect(describeOperationError("sync", new ApiError("Authentication required.", 401, "unauthorized")).sessionExpired).toBe(true);
  });

  it("keeps request id and maps 422 field details", () => {
    const view = describeOperationError("connect", new ApiError("Validation failed.", 422, "validation_error", "req-9", [
      { field: "body.email", message: "Too short", type: "string_too_short" },
      { field: "body.password", message: "Field required", type: "missing" },
    ]));
    expect(view.requestId).toBe("req-9");
    expect(view.fieldErrors).toEqual([
      { field: "email", message: "Too short" },
      { field: "password", message: "Field required" },
    ]);
  });

  it("handles non-API failures", () => {
    expect(describeOperationError("revoke", new Error("boom")).title).toBe("Не удалось отключить Яндекс Почту");
  });
});
