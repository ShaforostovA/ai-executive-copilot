import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "../lib/api";
import { createAuthValue, withAuth } from "../test/auth";
import type { AssistantChatResponse } from "../types";
import { AssistantPage } from "./AssistantPage";

vi.mock("../lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      assistantChat: vi.fn(),
      assistantConversations: vi.fn(),
      assistantConversation: vi.fn(),
      deleteAssistantConversation: vi.fn(),
    },
  };
});

const chatMock = vi.mocked(api.assistantChat);
const conversationsMock = vi.mocked(api.assistantConversations);
const conversationMock = vi.mocked(api.assistantConversation);
const deleteMock = vi.mocked(api.deleteAssistantConversation);
conversationsMock.mockResolvedValue([]);
const response: AssistantChatResponse = {
  conversation_id: "conversation-1",
  answer: "Срок — пятница.",
  insufficient_context: false,
  citations: [{
    citation_id: "citation-1",
    source_id: "source-1",
    source_type: "yandex_email",
    title: "Согласование бюджета",
    snippet: "Согласовать до пятницы.",
    score: 0.8,
    source_timestamp: "2026-12-14T10:00:00Z",
    source_url: null,
    segment_id: null,
    start_time: null,
    end_time: null,
  }],
  follow_up_question: null,
  history_persisted: false,
  data_origin: "DEMO",
};

afterEach(() => vi.clearAllMocks());

describe("AssistantPage", () => {
  it("retries history independently and preserves a draft after chat failure", async () => {
    conversationsMock.mockRejectedValueOnce(new Error("history")).mockResolvedValueOnce([]);
    chatMock.mockRejectedValueOnce(new Error("AI недоступен"));
    const user = userEvent.setup();
    render(<AssistantPage />, { wrapper: withAuth(createAuthValue(), ["/assistant"]) });
    await user.type(screen.getByLabelText("Ваш вопрос"), "Где отчёт?");
    await user.click(await screen.findByText("Повторить загрузку истории"));
    expect(await screen.findByText("Сохраненных диалогов пока нет.")).toBeVisible();
    expect(screen.queryByRole("alert")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Спросить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("AI недоступен");
    expect(screen.getByLabelText("Ваш вопрос")).toHaveValue("Где отчёт?");
  });

  it("renders grounded answers, citations and follow-up history", async () => {
    chatMock.mockResolvedValueOnce(response).mockResolvedValueOnce({
      ...response,
      history_persisted: true,
      citations: [{
        ...response.citations[0],
        source_type: "meeting_action_item",
        title: "Протокол планерки",
        start_time: 1.25,
        end_time: 4.5,
      }],
    });
    render(<AssistantPage />, { wrapper: withAuth(createAuthValue(), ["/assistant"]) });
    const user = userEvent.setup();

    await user.click(screen.getByRole("button", { name: "Какие письма сегодня требуют моего внимания?" }));
    await user.click(screen.getByRole("button", { name: "Спросить" }));
    expect(await screen.findByText("Срок — пятница.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Согласование бюджета" })).toHaveAttribute("href", "/sources/source-1");
    expect(chatMock).toHaveBeenNthCalledWith(1, "Какие письма сегодня требуют моего внимания?", null, []);

    await user.type(screen.getByLabelText("Ваш вопрос"), "А какой срок?");
    await user.click(screen.getByRole("button", { name: "Спросить" }));
    expect(chatMock).toHaveBeenNthCalledWith(2, "А какой срок?", "conversation-1", []);
    expect(await screen.findByText(/История диалога сохраняется в PostgreSQL/)).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Протокол планерки" })).toHaveAttribute("href", "/meetings/source-1");
  });

  it("shows insufficient context and expires the session on errors", async () => {
    chatMock.mockResolvedValueOnce({
      ...response,
      answer: "В доступных источниках недостаточно информации для ответа.",
      insufficient_context: true,
      citations: [],
      follow_up_question: "Уточните период.",
    });
    const auth = createAuthValue();
    render(<AssistantPage />, { wrapper: withAuth(auth, ["/assistant"]) });
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Ваш вопрос"), "Посторонний вопрос");
    await user.click(screen.getByRole("button", { name: "Спросить" }));
    expect(await screen.findByText("В доступных источниках недостаточно информации для ответа.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Уточните период." })).toBeInTheDocument();

    chatMock.mockRejectedValueOnce(new ApiError("Authentication required.", 401, "unauthorized"));
    await user.type(screen.getByLabelText("Ваш вопрос"), "Еще вопрос");
    await user.click(screen.getByRole("button", { name: "Спросить" }));
    await vi.waitFor(() => expect(auth.expireSession).toHaveBeenCalled());
  });
});


describe("conversation history management", () => {
  it("restores and deletes a previous conversation", async () => {
    conversationsMock.mockResolvedValueOnce([{
      conversation_id: "conversation-1",
      created_at: "2026-12-14T10:00:00Z",
      updated_at: "2026-12-14T10:05:00Z",
      message_count: 2,
      preview: "Первый вопрос",
    }]);
    conversationMock.mockResolvedValueOnce({
      conversation_id: "conversation-1",
      organization_id: "organization-1",
      owner_id: "owner-1",
      created_at: "2026-12-14T10:00:00Z",
      updated_at: "2026-12-14T10:05:00Z",
      messages: [
        {
          message_id: "message-1",
          role: "user",
          content: "Первый вопрос",
          created_at: "2026-12-14T10:00:00Z",
          citations: [],
        },
        {
          message_id: "message-2",
          role: "assistant",
          content: "Сохраненный ответ",
          created_at: "2026-12-14T10:01:00Z",
          citations: [],
        },
      ],
    });
    deleteMock.mockResolvedValueOnce(undefined);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    render(<AssistantPage />, { wrapper: withAuth(createAuthValue(), ["/assistant"]) });
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Первый вопрос" }));
    expect(await screen.findByText("Сохраненный ответ")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Удалить диалог Первый вопрос" }));
    await vi.waitFor(() => expect(deleteMock).toHaveBeenCalledWith("conversation-1"));
    expect(confirmSpy).toHaveBeenCalled();
    expect(await screen.findByText("Сохраненных диалогов пока нет.")).toBeInTheDocument();
    confirmSpy.mockRestore();
  });
});
