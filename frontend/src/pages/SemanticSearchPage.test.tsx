import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import { SemanticSearchPage } from "./SemanticSearchPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, semanticIndex: vi.fn(), semanticSearch: vi.fn() },
  };
});

const indexMock = vi.mocked(api.semanticIndex);
const searchMock = vi.mocked(api.semanticSearch);

afterEach(() => vi.clearAllMocks());

describe("SemanticSearchPage", () => {
  it("indexes on demand and renders verified source links", async () => {
    indexMock.mockResolvedValue({
      mode: "incremental",
      source_documents: 2,
      indexed_documents: 1,
      deleted_vectors: 0,
      indexed_vectors: 2,
      data_origin: "DEMO",
    });
    searchMock.mockResolvedValue({
      data_origin: "DEMO",
      results: [{
        source_id: "source-1",
        source_type: "yandex_email",
        title: "Согласование бюджета",
        snippet: "Подготовить решение до пятницы.",
        score: 0.82,
        source_timestamp: "2026-12-14T10:00:00Z",
        source_url: null,
        segment_id: null,
        start_time: null,
        end_time: null,
      }],
    });
    render(<SemanticSearchPage />, { wrapper: withAuth(createAuthValue(), ["/search"]) });
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Обновить индекс" }));
    expect(await screen.findByRole("status")).toHaveTextContent("в индексе: 2");
    await user.type(screen.getByLabelText("Запрос"), "срок бюджета");
    await user.selectOptions(screen.getByLabelText("Источник"), "yandex_email");
    await user.click(screen.getByRole("button", { name: "Найти" }));

    expect(await screen.findByRole("heading", { name: "Согласование бюджета" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть источник" })).toHaveAttribute("href", "/sources/source-1");
    expect(searchMock).toHaveBeenCalledWith("срок бюджета", ["yandex_email"], 10);
  });

  it("shows an honest empty state and expires the session on 401", async () => {
    searchMock.mockResolvedValueOnce({ results: [], data_origin: "DEMO" });
    const auth = createAuthValue();
    render(<SemanticSearchPage />, { wrapper: withAuth(auth, ["/search"]) });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Запрос"), "нет ответа");
    await user.click(screen.getByRole("button", { name: "Найти" }));
    expect(await screen.findByText("В проиндексированном контексте ничего не найдено")).toBeInTheDocument();

    searchMock.mockRejectedValueOnce(new ApiError("Authentication required.", 401, "unauthorized"));
    await user.click(screen.getByRole("button", { name: "Найти" }));
    await vi.waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});
