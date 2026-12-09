import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./api";
import type { Digest, IntegrationStatus, YandexSyncResponse } from "../types";

const digest: Digest = {
  digest_id: "digest-1",
  generated_at: "2026-11-25T12:05:00Z",
  attention_items: [],
  integrations: [],
  data_origin: "DEMO",
};

const integration: IntegrationStatus = {
  integration_id: "connection-1",
  provider: "yandex_email",
  status: "NOT_CONFIGURED",
  last_sync_at: null,
  detail: "Yandex Mail configured; first sync has not completed.",
  data_origin: "LIVE",
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function stubFetch(response: Response) {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function lastInit(fetchMock: ReturnType<typeof vi.fn>): RequestInit {
  return fetchMock.mock.calls[0][1] as RequestInit;
}

afterEach(() => vi.unstubAllGlobals());

describe("API client", () => {
  it("uses server cookies and typed dashboard response", async () => {
    const fetchMock = stubFetch(jsonResponse(digest));
    await expect(api.dashboard()).resolves.toEqual(digest);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/dashboard",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("preserves structured backend errors", async () => {
    stubFetch(jsonResponse({
      error: { code: "unauthorized", message: "Authentication required.", request_id: "request-1" },
    }, 401));
    await expect(api.me()).rejects.toMatchObject({
      status: 401,
      code: "unauthorized",
      requestId: "request-1",
    });
  });

  it("lists integrations with GET", async () => {
    const fetchMock = stubFetch(jsonResponse([integration]));
    await expect(api.integrations()).resolves.toEqual([integration]);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations");
    expect(lastInit(fetchMock).method).toBeUndefined();
  });

  it("posts Yandex connect payload as JSON with cookies and request id", async () => {
    const fetchMock = stubFetch(jsonResponse({ integration }));
    const response = await api.connectYandex({ email: "user@yandex.ru", password: "app-password", folder: "INBOX" });
    expect(response.integration).toEqual(integration);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations/yandex/connect");
    const init = lastInit(fetchMock);
    expect(init.method).toBe("POST");
    expect(init.credentials).toBe("include");
    expect(JSON.parse(init.body as string)).toEqual({ email: "user@yandex.ru", password: "app-password", folder: "INBOX" });
    expect(init.headers).toMatchObject({
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-Request-ID": expect.any(String),
    });
  });

  it("reads Yandex scheduler status", async () => {
    const status = { enabled: true, active: true, interval_seconds: 300, max_concurrent_syncs: 2 };
    const fetchMock = stubFetch(jsonResponse(status));
    await expect(api.yandexScheduler()).resolves.toEqual(status);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations/yandex/scheduler");
    expect(lastInit(fetchMock).method).toBeUndefined();
  });

  it("verifies IMAP credentials with an empty POST", async () => {
    const fetchMock = stubFetch(jsonResponse({ integration }));
    await expect(api.verifyYandex()).resolves.toEqual({ integration });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations/yandex/verify");
    expect(lastInit(fetchMock).method).toBe("POST");
    expect(lastInit(fetchMock).body).toBeUndefined();
  });

  it("starts sync with an empty POST and returns counters", async () => {
    const result: YandexSyncResponse = {
      connection_id: "connection-1",
      imported_messages: 2,
      analyzed_messages: 1,
      last_uid: 17,
      uid_validity: "42",
    };
    const fetchMock = stubFetch(jsonResponse(result));
    await expect(api.syncYandex()).resolves.toEqual(result);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations/yandex/sync");
    expect(lastInit(fetchMock).method).toBe("POST");
    expect(lastInit(fetchMock).body).toBeUndefined();
  });

  it("revokes with DELETE and resolves 204 without parsing a body", async () => {
    const fetchMock = stubFetch(new Response(null, { status: 204 }));
    await expect(api.revokeYandex()).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/integrations/yandex");
    expect(lastInit(fetchMock).method).toBe("DELETE");
  });

  it("keeps 422 validation details", async () => {
    stubFetch(jsonResponse({
      error: {
        code: "validation_error",
        message: "Request validation failed.",
        request_id: "request-2",
        details: [{ field: "body.email", message: "String should have at least 3 characters", type: "string_too_short" }],
      },
    }, 422));
    const error = await api.connectYandex({ email: "a", password: "x" }).catch((reason: unknown) => reason);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 422, code: "validation_error" });
    expect((error as ApiError).details?.[0].field).toBe("body.email");
  });

  it("falls back for non-JSON gateway errors", async () => {
    stubFetch(new Response("<html>Bad gateway</html>", { status: 502, headers: { "X-Request-ID": "gw-1" } }));
    await expect(api.syncYandex()).rejects.toMatchObject({ status: 502, code: "http_error", requestId: "gw-1" });
  });

  it("maps network failures without leaking request bodies", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await api.connectYandex({ email: "user@yandex.ru", password: "secret-app-password" })
      .then(() => { throw new Error("expected failure"); }, (reason: unknown) => reason as ApiError);
    expect(error).toMatchObject({ status: 0, code: "network_error" });
    expect(JSON.stringify(error)).not.toContain("secret-app-password");
    expect(error.message).not.toContain("secret-app-password");
  });
});
