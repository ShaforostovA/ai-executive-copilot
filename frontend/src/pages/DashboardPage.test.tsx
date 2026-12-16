import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "../auth/AuthContext";
import { ApiError, api } from "../lib/api";
import type { Digest } from "../types";
import { meetingsApi } from "../meetings/api";
import { DashboardPage } from "./DashboardPage";

vi.mock("../meetings/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../meetings/api")>();
  return { ...actual, meetingsApi: { ...actual.meetingsApi, actionItems: vi.fn() } };
});

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, api: { ...actual.api, dashboard: vi.fn(), syncYandex: vi.fn() } };
});

const dashboardMock = vi.mocked(api.dashboard);
const syncMock = vi.mocked(api.syncYandex);
const actionItemsMock = vi.mocked(meetingsApi.actionItems);
const authValue = {
  user: { user_id: "owner-1", organization_id: "tenant-1", organization_slug: "demo", email: "demo@example.test" },
  loading: false,
  error: null,
  login: vi.fn(),
  logout: vi.fn(),
  expireSession: vi.fn(),
};
const digest: Digest = {
  digest_id: "digest-1",
  generated_at: "2026-11-25T12:05:00Z",
  attention_items: [{
    item_id: "item-1",
    tenant_id: "tenant-1",
    owner_id: "owner-1",
    source_id: "source-1",
    source_type: "yandex_email",
    source_title: "Synthetic source title",
    score: 82,
    summary: "Synthetic dashboard item",
    importance_reason: "Synthetic reason",
    next_step: "Synthetic action",
    source_timestamp: "2026-11-25T12:00:00Z",
    data_origin: "DEMO",
  }],
  integrations: [],
  data_origin: "DEMO",
};

function renderDashboard() {
  return render(
    <AuthContext.Provider value={authValue}>
      <DashboardPage />
    </AuthContext.Provider>,
    { wrapper: MemoryRouter },
  );
}

beforeEach(() => actionItemsMock.mockResolvedValue([]));
afterEach(() => vi.clearAllMocks());

describe("DashboardPage", () => {
  it("renders attention items and DEMO origin", async () => {
    dashboardMock.mockResolvedValue(digest);
    renderDashboard();
    expect(await screen.findByText("Synthetic dashboard item")).toBeInTheDocument();
    expect(screen.getAllByText("DEMO").length).toBeGreaterThan(0);
  });

  it("renders real meeting action items with review state and source link", async () => {
    dashboardMock.mockResolvedValue(digest);
    actionItemsMock.mockResolvedValue([{
      item_id: "action-1",
      recording_id: "meeting-1",
      recording_title: "Синтетическая планерка",
      text: "Подготовить отчет",
      assignee: "Анна",
      due_date: "2026-12-18",
      due_text: "до 18.12",
      origin: "ai",
      review_status: "proposed",
      mock_transcript: true,
      updated_at: "2026-12-16T10:00:00Z",
    }]);
    renderDashboard();
    const link = await screen.findByRole("link", { name: "Подготовить отчет" });
    expect(link).toHaveAttribute("href", "/meetings/meeting-1");
    expect(screen.getByText("Анна")).toBeInTheDocument();
    expect(screen.getByText("Требует подтверждения")).toBeInTheDocument();
    expect(screen.getByText("MOCK")).toBeInTheDocument();
  });

  it("renders empty state", async () => {
    dashboardMock.mockResolvedValue({ ...digest, attention_items: [] });
    renderDashboard();
    expect(await screen.findByText("Срочных событий нет")).toBeInTheDocument();
  });

  it("renders error state and retries", async () => {
    dashboardMock
      .mockRejectedValueOnce(new ApiError("Temporary failure", 500, "internal_error"))
      .mockResolvedValueOnce(digest);
    renderDashboard();
    expect(await screen.findByText("Temporary failure")).toBeInTheDocument();
    screen.getByRole("button", { name: "Повторить" }).click();
    expect(await screen.findByText("Synthetic dashboard item")).toBeInTheDocument();
    expect(dashboardMock).toHaveBeenCalledTimes(2);
  });

  it("syncs Yandex Mail and reloads the dashboard digest", async () => {
    const user = userEvent.setup();
    const yandex = {
      integration_id: "connection-1",
      provider: "yandex_email",
      status: "CONNECTED" as const,
      last_sync_at: "2026-12-07T10:00:00Z",
      detail: "Yandex Mail synchronized read-only.",
      data_origin: "LIVE" as const,
    };
    dashboardMock
      .mockResolvedValueOnce({ ...digest, attention_items: [], integrations: [yandex], data_origin: "LIVE" })
      .mockResolvedValueOnce({
        ...digest,
        attention_items: [{ ...digest.attention_items[0], item_id: "item-2", summary: "Fresh mailbox item", data_origin: "LIVE" }],
        integrations: [yandex],
        data_origin: "LIVE",
      });
    syncMock.mockResolvedValue({ connection_id: "connection-1", imported_messages: 1, analyzed_messages: 1, last_uid: 18, uid_validity: "42" });
    renderDashboard();
    expect(await screen.findByText("Срочных событий нет")).toBeInTheDocument();
    expect(screen.getByText("Яндекс Почта")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Синхронизировать" }));
    expect(await screen.findByText("Fresh mailbox item")).toBeInTheDocument();
    expect(screen.getByText("Синхронизация завершена")).toBeInTheDocument();
    expect(dashboardMock).toHaveBeenCalledTimes(2);
    expect(syncMock).toHaveBeenCalledTimes(1);
  });

  it("does not offer sync without a Yandex connection", async () => {
    dashboardMock.mockResolvedValue(digest);
    renderDashboard();
    expect(await screen.findByText("Synthetic dashboard item")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Синхронизировать" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Управлять интеграциями" })).toHaveAttribute("href", "/integrations");
  });
});


describe("DashboardPage attention filters", () => {
  const richDigest: Digest = {
    ...digest,
    attention_items: [
      digest.attention_items[0],
      {
        ...digest.attention_items[0],
        item_id: "item-2",
        source_id: "source-2",
        source_type: "calendar",
        source_title: "Weekly planning",
        score: 50,
        summary: "Prepare the planning session",
        data_origin: "LIVE",
      },
    ],
  };

  it("groups events and searches by source title", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();

    expect(await screen.findByRole("heading", { name: "Высокий · 1" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Средний · 1" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Поиск по событиям"), "Weekly");

    expect(screen.getByText("Weekly planning")).toBeInTheDocument();
    expect(screen.queryByText("Synthetic source title")).not.toBeInTheDocument();
    expect(screen.getByText("Показано 1 из 2")).toBeInTheDocument();
  });

  it("filters by source and priority and resets empty results", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();

    await user.selectOptions(await screen.findByLabelText("Источник"), "calendar");
    expect(screen.getByText("Weekly planning")).toBeInTheDocument();
    expect(screen.queryByText("Synthetic source title")).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Приоритет"), "critical");
    expect(await screen.findByText("Нет событий по выбранным фильтрам")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Сбросить фильтры" })[0]);
    expect(await screen.findByText("Synthetic source title")).toBeInTheDocument();
    expect(screen.getByText("Weekly planning")).toBeInTheDocument();
  });
});
