import { render, screen } from "@testing-library/react";
import { Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { SourceDetail } from "../types";
import { SourcePage } from "./SourcePage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, api: { ...actual.api, source: vi.fn() } };
});

const sourceMock = vi.mocked(api.source);
const source: SourceDetail = {
  source_id: "source-1",
  tenant_id: "tenant-1",
  owner_id: "owner-1",
  external_id: "42:17",
  source_type: "yandex_email",
  title: "Synthetic subject",
  content: "Synthetic plain-text body\nsecond line",
  source_timestamp: "2026-12-07T10:17:00Z",
  source_url: null,
  data_origin: "LIVE",
};

function renderSource(auth = createAuthValue()) {
  render(
    <Routes><Route path="/sources/:sourceId" element={<SourcePage />} /></Routes>,
    { wrapper: withAuth(auth, ["/sources/source-1"]) },
  );
  return auth;
}

afterEach(() => vi.clearAllMocks());

describe("SourcePage", () => {
  it("shows the stored message and a missing-link state for Yandex sources", async () => {
    sourceMock.mockResolvedValue(source);
    renderSource();
    expect(await screen.findByRole("heading", { name: "Synthetic subject" })).toBeInTheDocument();
    expect(screen.getByText(/Synthetic plain-text body/)).toBeInTheDocument();
    expect(screen.getByText("Яндекс Почта · 42:17")).toBeInTheDocument();
    expect(screen.getByText("Ссылка на оригинал недоступна")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Открыть оригинал/ })).not.toBeInTheDocument();
    expect(sourceMock).toHaveBeenCalledWith("source-1");
  });

  it("renders a safe external link for HTTPS URLs", async () => {
    sourceMock.mockResolvedValue({ ...source, source_type: "synthetic", source_url: "https://example.test/messages/1" });
    renderSource();
    const link = await screen.findByRole("link", { name: /Открыть оригинал \(example\.test\)/ });
    expect(link).toHaveAttribute("href", "https://example.test/messages/1");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("does not render non-HTTPS links as clickable", async () => {
    sourceMock.mockResolvedValue({ ...source, source_url: "http://example.test/messages/1" });
    renderSource();
    expect(await screen.findByText("Ссылка на оригинал скрыта")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Открыть оригинал/ })).not.toBeInTheDocument();
  });

  it("shows not-found errors", async () => {
    sourceMock.mockRejectedValue(new ApiError("Source not found.", 404, "not_found"));
    renderSource();
    expect(await screen.findByRole("alert")).toHaveTextContent("Source not found.");
  });

  it("expires the session on 401", async () => {
    sourceMock.mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized"));
    const auth = renderSource();
    await vi.waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});
