import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext } from "../auth/AuthContext";
import { ApiError, api } from "../lib/api";
import type { AttentionItem, Digest, IntegrationStatus, SourceDetail } from "../types";
import { DashboardPage } from "./DashboardPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return { ...actual, api: { ...actual.api, dashboard: vi.fn(), syncYandex: vi.fn(), source: vi.fn() } };
});

const dashboardMock = vi.mocked(api.dashboard);
const syncMock = vi.mocked(api.syncYandex);
const sourceMock = vi.mocked(api.source);
const authValue = {
  user: { user_id: "owner-1", organization_id: "tenant-1", organization_slug: "demo", email: "demo@example.test" },
  loading: false,
  error: null,
  login: vi.fn(),
  logout: vi.fn(),
  expireSession: vi.fn(),
};

function attention(id: string, score: number, summary: string, overrides: Partial<AttentionItem> = {}): AttentionItem {
  return {
    item_id: `item-${id}`,
    tenant_id: "tenant-1",
    owner_id: "owner-1",
    source_id: `source-${id}`,
    score,
    summary,
    importance_reason: `Reason for ${summary}`,
    next_step: `Action for ${summary}`,
    source_timestamp: "2026-11-25T12:00:00Z",
    data_origin: "DEMO",
    ...overrides,
  };
}

function sourceFor(id: string, type: string, content = `Body of ${id}`): SourceDetail {
  return {
    source_id: `source-${id}`,
    tenant_id: "tenant-1",
    owner_id: "owner-1",
    external_id: `ext-${id}`,
    source_type: type,
    title: `Subject ${id}`,
    content,
    source_timestamp: "2026-11-25T12:00:00Z",
    source_url: null,
    data_origin: "LIVE",
  };
}

const digest: Digest = {
  digest_id: "digest-1",
  generated_at: "2026-11-25T12:05:00Z",
  attention_items: [{
    item_id: "item-1",
    tenant_id: "tenant-1",
    owner_id: "owner-1",
    source_id: "source-1",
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

const yandex: IntegrationStatus = {
  integration_id: "connection-1",
  provider: "yandex_email",
  status: "CONNECTED",
  last_sync_at: "2026-12-07T10:00:00Z",
  detail: "Yandex Mail synchronized read-only.",
  data_origin: "LIVE",
};

const richDigest: Digest = {
  ...digest,
  attention_items: [
    attention("a", 95, "Approve supplier invoice"),
    attention("b", 88, "Board meeting moved"),
    attention("c", 65, "Client asks for discount"),
    attention("d", 20, "Corporate newsletter"),
  ],
  integrations: [yandex],
  data_origin: "LIVE",
};
const richSources: Record<string, SourceDetail> = {
  "source-a": sourceFor("a", "yandex_email", "Invoice 4512 must be paid today"),
  "source-b": sourceFor("b", "yandex_email"),
  "source-c": sourceFor("c", "yandex_email", "Renewal discount request"),
  "source-d": sourceFor("d", "synthetic"),
};

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{location.search}</output>;
}

function renderDashboard(initialEntry = "/") {
  return render(
    <AuthContext.Provider value={authValue}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/" element={<><DashboardPage /><LocationProbe /></>} />
        </Routes>
      </MemoryRouter>
    </AuthContext.Provider>,
  );
}

beforeEach(() => {
  sourceMock.mockImplementation(async (id: string) => {
    const found = richSources[id];
    if (!found) throw new ApiError("Source not found.", 404, "not_found");
    return found;
  });
});
afterEach(() => vi.clearAllMocks());

function headingNames() {
  return screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
}

describe("DashboardPage", () => {
  it("renders attention items and DEMO origin", async () => {
    dashboardMock.mockResolvedValue(digest);
    renderDashboard();
    expect(await screen.findByText("Synthetic dashboard item")).toBeInTheDocument();
    expect(screen.getAllByText("DEMO").length).toBeGreaterThan(0);
  });

  it("renders empty state", async () => {
    dashboardMock.mockResolvedValue({ ...digest, attention_items: [] });
    renderDashboard();
    expect(await screen.findByText("Срочных событий нет")).toBeInTheDocument();
  });

  it("offers to connect a source when nothing is connected", async () => {
    dashboardMock.mockResolvedValue({ ...digest, attention_items: [] });
    renderDashboard();
    expect(await screen.findByRole("link", { name: "Подключить Яндекс Почту" })).toHaveAttribute("href", "/integrations");
  });

  it("points to sync when Yandex Mail is connected but nothing was analysed", async () => {
    dashboardMock.mockResolvedValue({ ...digest, attention_items: [], integrations: [yandex] });
    renderDashboard();
    expect(await screen.findByText(/Запустите синхронизацию/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Подключить Яндекс Почту" })).not.toBeInTheDocument();
  });

  it("renders error state and retries", async () => {
    dashboardMock
      .mockRejectedValueOnce(new ApiError("Temporary failure", 500, "internal_error", "req-500"))
      .mockResolvedValueOnce(digest);
    renderDashboard();
    expect(await screen.findByText("Temporary failure")).toBeInTheDocument();
    expect(screen.getByText("req-500")).toBeInTheDocument();
    screen.getByRole("button", { name: "Повторить" }).click();
    expect(await screen.findByText("Synthetic dashboard item")).toBeInTheDocument();
    expect(dashboardMock).toHaveBeenCalledTimes(2);
  });

  it("shows a loading placeholder", async () => {
    dashboardMock.mockReturnValue(new Promise(() => undefined));
    renderDashboard();
    expect(screen.getByText("Загружаем приоритеты…")).toBeInTheDocument();
  });

  it("expires the session on 401", async () => {
    dashboardMock.mockRejectedValue(new ApiError("Authentication required.", 401, "unauthorized"));
    renderDashboard();
    await waitFor(() => expect(authValue.expireSession).toHaveBeenCalled());
  });

  it("groups events by priority band with counts", async () => {
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    expect(await screen.findByText("Approve supplier invoice")).toBeInTheDocument();
    const names = headingNames();
    expect(names.slice(0, 3)).toEqual(["Срочно2", "Высокий1", "Низкий1"]);
    const urgent = screen.getByRole("region", { name: /^Срочно/ });
    expect(within(urgent).getAllByRole("article")).toHaveLength(2);
    expect(screen.getByText("Всего событий: 4")).toBeInTheDocument();
  });

  it("collapses and expands a priority group", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    await screen.findByText("Approve supplier invoice");
    const toggle = screen.getByRole("button", { name: "Свернуть группу «Срочно»" });
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("Approve supplier invoice")).not.toBeVisible();
    await user.click(toggle);
    expect(screen.getByText("Approve supplier invoice")).toBeVisible();
  });

  it("searches AI fields and loaded message text and keeps the query in the URL", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    await screen.findByText("Approve supplier invoice");
    await user.type(screen.getByLabelText("Поиск по событиям"), "discount");
    await waitFor(() => expect(screen.getByText("Найдено событий: 1 из 4")).toBeInTheDocument());
    expect(screen.getByText("Client asks for discount")).toBeInTheDocument();
    expect(screen.queryByText("Approve supplier invoice")).not.toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("q=discount");

    await user.clear(screen.getByLabelText("Поиск по событиям"));
    await waitFor(() => expect(sourceMock).toHaveBeenCalledTimes(4));
    await user.type(screen.getByLabelText("Поиск по событиям"), "invoice 4512");
    await waitFor(() => expect(screen.getByText("Найдено событий: 1 из 4")).toBeInTheDocument());
    expect(screen.getByText("Approve supplier invoice")).toBeInTheDocument();
  });

  it("filters by importance and source and resets filters", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    await screen.findByText("Approve supplier invoice");
    const filters = screen.getByRole("search", { name: "Поиск и фильтры событий" });

    await user.click(within(filters).getByRole("button", { name: /^Высокий/ }));
    expect(within(filters).getByRole("button", { name: /^Высокий/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Найдено событий: 1 из 4")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("priority=high");

    await user.click(within(filters).getByRole("button", { name: /^Высокий/ }));
    const sourceChip = await within(filters).findByRole("button", { name: /^Синтетический источник/ });
    await user.click(sourceChip);
    expect(screen.getByText("Найдено событий: 1 из 4")).toBeInTheDocument();
    expect(screen.getByText("Corporate newsletter")).toBeInTheDocument();

    await user.click(within(filters).getByRole("button", { name: "Сбросить фильтры" }));
    expect(screen.getByText("Всего событий: 4")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent(/^$/);
  });

  it("restores filters from the URL and shows a no-results state", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard("/?q=nothing-matches&priority=critical");
    expect(await screen.findByText("Ничего не найдено")).toBeInTheDocument();
    expect(screen.getByLabelText("Поиск по событиям")).toHaveValue("nothing-matches");
    const resets = screen.getAllByRole("button", { name: "Сбросить фильтры" });
    await user.click(resets[resets.length - 1]);
    expect(await screen.findByText("Approve supplier invoice")).toBeInTheDocument();
  });

  it("marks unavailable sources instead of hiding them", async () => {
    sourceMock.mockImplementation(async (id: string) => {
      if (id === "source-d") throw new ApiError("Source not found.", 404, "not_found");
      return richSources[id];
    });
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    const filters = await screen.findByRole("search", { name: "Поиск и фильтры событий" });
    expect(await within(filters).findByRole("button", { name: /^Источник недоступен/ })).toBeInTheDocument();
  });

  it("previews the original message inside a card", async () => {
    const user = userEvent.setup();
    dashboardMock.mockResolvedValue(richDigest);
    renderDashboard();
    const card = (await screen.findByText("Approve supplier invoice")).closest("article")!;
    const toggle = within(card).getByRole("button", { name: "Показать сообщение" });
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(await within(card).findByText("Invoice 4512 must be paid today")).toBeInTheDocument();
    expect(within(card).getByText("Subject a")).toBeInTheDocument();
    await user.click(within(card).getByRole("button", { name: "Скрыть сообщение" }));
    expect(within(card).queryByText("Subject a")).not.toBeInTheDocument();
  });

  it("refreshes the digest without hiding current cards", async () => {
    const user = userEvent.setup();
    let resolveRefresh!: (value: Digest) => void;
    dashboardMock
      .mockResolvedValueOnce(richDigest)
      .mockReturnValueOnce(new Promise((resolve) => { resolveRefresh = resolve; }));
    renderDashboard();
    await screen.findByText("Approve supplier invoice");
    await user.click(screen.getByRole("button", { name: "Обновить" }));
    expect(screen.getByRole("button", { name: "Обновляем…" })).toBeDisabled();
    expect(screen.getByText("Approve supplier invoice")).toBeInTheDocument();
    resolveRefresh({ ...richDigest, attention_items: [attention("e", 99, "Fresh urgent item")] });
    expect(await screen.findByText("Fresh urgent item")).toBeInTheDocument();
  });

  it("syncs Yandex Mail and reloads the dashboard digest", async () => {
    const user = userEvent.setup();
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
