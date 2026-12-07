import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../lib/api";
import type { SourceDetail } from "../types";
import { SOURCE_CONCURRENCY, SourceStore } from "./sourceStore";

function detail(id: string): SourceDetail {
  return {
    source_id: id, tenant_id: "t", owner_id: "o", external_id: id, source_type: "yandex_email",
    title: id, content: id, source_timestamp: "2026-12-07T10:00:00Z", source_url: null, data_origin: "LIVE",
  };
}

function controllable() {
  const pending = new Map<string, { resolve: (value: SourceDetail) => void; reject: (reason: unknown) => void }>();
  const fetchSource = vi.fn((id: string) => new Promise<SourceDetail>((resolve, reject) => pending.set(id, { resolve, reject })));
  return { pending, fetchSource };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("SourceStore", () => {
  it("limits concurrency and deduplicates requests", async () => {
    const { pending, fetchSource } = controllable();
    const store = new SourceStore(fetchSource);
    const ids = ["a", "b", "c", "d", "e", "f"];
    store.ensure(ids);
    store.ensure(["a", "b"]);
    expect(fetchSource).toHaveBeenCalledTimes(SOURCE_CONCURRENCY);
    expect(store.get("f")).toEqual({ status: "loading" });
    pending.get("a")!.resolve(detail("a"));
    await flush();
    expect(store.get("a")).toEqual({ status: "ready", source: detail("a") });
    expect(fetchSource).toHaveBeenCalledTimes(SOURCE_CONCURRENCY + 1);
    ["b", "c", "d", "e"].forEach((id) => pending.get(id)!.resolve(detail(id)));
    await flush();
    pending.get("f")!.resolve(detail("f"));
    await flush();
    expect(fetchSource).toHaveBeenCalledTimes(ids.length);
  });

  it("records 404 as not found and other errors as retryable", async () => {
    const fetchSource = vi.fn()
      .mockRejectedValueOnce(new ApiError("Source not found.", 404, "not_found"))
      .mockRejectedValueOnce(new ApiError("Internal server error.", 500, "internal_error"))
      .mockResolvedValueOnce(detail("b"));
    const store = new SourceStore(fetchSource);
    const listener = vi.fn();
    store.subscribe(listener);
    store.ensure(["a", "b"]);
    await flush();
    expect(store.get("a")).toMatchObject({ status: "error", notFound: true });
    expect(store.get("b")).toMatchObject({ status: "error", notFound: false, message: "Internal server error." });
    store.retry("b");
    await flush();
    expect(store.get("b")).toEqual({ status: "ready", source: detail("b") });
    expect(listener).toHaveBeenCalled();
  });

  it("reports 401 to the unauthorized handler without caching", async () => {
    const store = new SourceStore(vi.fn().mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized")));
    const handler = vi.fn();
    store.setUnauthorizedHandler(handler);
    store.ensure(["a"]);
    await flush();
    expect(handler).toHaveBeenCalledTimes(1);
    expect(store.get("a")).toBeUndefined();
  });
});
