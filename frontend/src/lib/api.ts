import type {
  CalendarEventsResponse,
  CalendarListResponse,
  CalendarSchedulerStatus,
  CalendarSyncResponse,
  AssistantChatResponse,
  Conversation,
  ConversationSummary,
  Digest,
  ErrorDetail,
  ErrorResponse,
  IntegrationStatus,
  LoginCredentials,
  Principal,
  SemanticIndexResponse,
  SemanticSearchResponse,
  SemanticSourceType,
  SourceDetail,
  YandexCalendarConnectRequest,
  YandexConnectRequest,
  YandexConnectResponse,
  YandexSchedulerStatus,
  YandexSyncResponse,
} from "../types";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";

/** Status used for failures where no HTTP response was received at all. */
export const NETWORK_ERROR_STATUS = 0;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code: string,
    readonly requestId?: string,
    readonly details?: ErrorDetail[],
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      credentials: "include",
      headers: {
        Accept: "application/json",
        "X-Request-ID": crypto.randomUUID(),
        ...init?.headers,
      },
    });
  } catch {
    // Request bodies (including mailbox passwords) are intentionally not attached to the error.
    throw new ApiError("Нет соединения с сервером.", NETWORK_ERROR_STATUS, "network_error");
  }
  if (!response.ok) {
    let payload: ErrorResponse | undefined;
    try {
      payload = (await response.json()) as ErrorResponse;
    } catch {
      payload = undefined;
    }
    throw new ApiError(
      payload?.error?.message ?? "Сервис временно недоступен.",
      response.status,
      payload?.error?.code ?? "http_error",
      payload?.error?.request_id ?? response.headers.get("X-Request-ID") ?? undefined,
      payload?.error?.details,
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export function postJson<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function putJson<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const api = {
  services: () => request<{ name: string; mode: string; setup: string; last_success: string | null; problem: string | null }[]>("/api/v1/system/services"),
  me: () => request<Principal>("/api/v1/auth/me"),
  login: (credentials: LoginCredentials) => postJson<Principal>("/api/v1/auth/login", credentials),
  logout: () => request<void>("/api/v1/auth/logout", { method: "POST" }),
  preferences: (id: string, hidden: boolean, manual_score: number | null) =>
    putJson<void>('/api/v1/dashboard/sources/' + encodeURIComponent(id), { hidden, manual_score }),
  dashboard: () => request<Digest>("/api/v1/dashboard"),
  source: (sourceId: string) =>
    request<SourceDetail>(`/api/v1/sources/${encodeURIComponent(sourceId)}`),
  integrations: () => request<IntegrationStatus[]>("/api/v1/integrations"),
  yandexScheduler: () =>
    request<YandexSchedulerStatus>("/api/v1/integrations/yandex/scheduler"),
  folders: () => request<string[]>("/api/v1/integrations/yandex/folders"),
  connectYandex: (payload: YandexConnectRequest) =>
    postJson<YandexConnectResponse>("/api/v1/integrations/yandex/connect", payload),
  /** Verifies IMAP credentials without reading messages or invoking the AI provider. */
  verifyYandex: () =>
    request<YandexConnectResponse>("/api/v1/integrations/yandex/verify", { method: "POST" }),
  /** Runs one manual sync batch. The response has counters only; reload the Dashboard afterwards. */
  syncYandex: () =>
    request<YandexSyncResponse>("/api/v1/integrations/yandex/sync", { method: "POST" }),
  revokeYandex: () => request<void>("/api/v1/integrations/yandex", { method: "DELETE" }),
  connectCalendar: (payload: YandexCalendarConnectRequest) =>
    postJson<YandexConnectResponse>("/api/v1/integrations/calendar/yandex/connect", payload),
  verifyCalendar: () =>
    request<YandexConnectResponse>("/api/v1/integrations/calendar/yandex/verify", { method: "POST" }),
  calendars: () => request<CalendarListResponse>("/api/v1/integrations/calendar/yandex/calendars"),
  selectCalendars: (calendarIds: string[]) =>
    putJson<CalendarListResponse>("/api/v1/integrations/calendar/yandex/selection", {
      calendar_ids: calendarIds,
    }),
  syncCalendar: () =>
    request<CalendarSyncResponse>("/api/v1/integrations/calendar/yandex/sync", { method: "POST" }),
  revokeCalendar: () =>
    request<void>("/api/v1/integrations/calendar/yandex", { method: "DELETE" }),
  calendarScheduler: () =>
    request<CalendarSchedulerStatus>("/api/v1/integrations/calendar/yandex/scheduler"),
  calendarEvents: (start: string, end: string) =>
    request<CalendarEventsResponse>(
      `/api/v1/calendar/events?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
    ),
  semanticIndex: (mode: "incremental" | "rebuild") =>
    postJson<SemanticIndexResponse>("/api/v1/semantic/index", { mode }),
  semanticSearch: (query: string, sourceTypes: SemanticSourceType[], limit = 5) =>
    postJson<SemanticSearchResponse>("/api/v1/semantic/search", {
      query,
      source_types: sourceTypes,
      limit,
    }),
  assistantChat: (
    question: string,
    conversationId: string | null,
    sourceTypes: SemanticSourceType[],
    limit = 5,
  ) =>
    postJson<AssistantChatResponse>("/api/v1/assistant/chat", {
      question,
      conversation_id: conversationId,
      source_types: sourceTypes,
      limit,
    }),
  assistantConversations: () =>
    request<ConversationSummary[]>("/api/v1/assistant/conversations"),
  assistantConversation: (conversationId: string) =>
    request<Conversation>(`/api/v1/assistant/conversations/${encodeURIComponent(conversationId)}`),
  deleteAssistantConversation: (conversationId: string) =>
    request<void>(
      `/api/v1/assistant/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    ),
};
