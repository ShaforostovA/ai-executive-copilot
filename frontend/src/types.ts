export type DataOrigin = "DEMO" | "LIVE";
export type IntegrationState = "NOT_CONFIGURED" | "CONNECTED" | "DEGRADED" | "ERROR";

export interface Principal {
  setup_pending?: boolean;
  user_id: string;
  organization_id: string;
  organization_slug: string;
  email: string;
}

export interface LoginCredentials {
  organization_slug: string;
  email: string;
  password: string;
}

export interface AttentionItem {
  manual_score?: number | null;
  hidden?: boolean;
  item_id: string;
  tenant_id: string;
  owner_id: string;
  source_id: string;
  source_type?: string;
  source_title?: string;
  score: number;
  summary: string;
  importance_reason: string;
  next_step: string;
  source_timestamp: string;
  deadline_at?: string | null;
  deadline_text?: string | null;
  deadline_timezone?: string | null;
  data_origin: DataOrigin;
}

export interface IntegrationStatus {
  folders?: string[];
  integration_id: string;
  provider: string;
  status: IntegrationState;
  last_sync_at: string | null;
  detail: string;
  data_origin: DataOrigin;
  /** Optional for compatibility with pre-lifecycle backends and route-mocked fixtures. */
  credentials_configured?: boolean;
}

export interface SourceDetail {
  source_id: string;
  tenant_id: string;
  owner_id: string;
  external_id: string;
  source_type: string;
  title: string;
  content: string;
  source_timestamp: string;
  source_url: string | null;
  data_origin: DataOrigin;
}

export interface Digest {
  digest_id: string;
  generated_at: string;
  attention_items: AttentionItem[];
  integrations: IntegrationStatus[];
  data_origin: DataOrigin;
}

export interface ErrorResponse {
  error: {
    code: string;
    message: string;
    request_id: string;
    details?: ErrorDetail[];
  };
}

export interface ErrorDetail {
  field: string;
  message: string;
  type: string;
}

/** Provider identifier used by the backend for Yandex Mail connections. */
export const YANDEX_PROVIDER = "yandex_email";

/** `POST /api/v1/integrations/yandex/connect` request (see docs/API_CONTRACT.md §9). */
export interface YandexConnectRequest {
  email: string;
  /** Yandex application password. Never persist it in browser storage or logs. */
  password: string;
  folder?: string;
  folders?: string[];
  initial_days?: number;
}

export interface YandexConnectResponse {
  integration: IntegrationStatus;
}

export interface YandexSchedulerStatus {
  enabled: boolean;
  active: boolean;
  interval_seconds: number;
  max_concurrent_syncs: number;
}

/** `POST /api/v1/integrations/yandex/sync` response. Contains counters only, no Digest. */
export interface YandexSyncResponse {
  connection_id: string;
  imported_messages: number;
  analyzed_messages: number;
  last_uid: number;
  uid_validity: string;
}


export const YANDEX_CALENDAR_PROVIDER = "yandex_calendar";

export interface YandexCalendarConnectRequest {
  email: string;
  password: string;
}

export type CalendarView = "day" | "week";

export interface CalendarCollection {
  calendar_id: string;
  name: string;
  color: string | null;
  selected: boolean;
}

export interface CalendarListResponse {
  calendars: CalendarCollection[];
}

export interface CalendarSchedulerStatus {
  enabled: boolean;
  active: boolean;
  interval_seconds: number;
  max_concurrent_syncs: number;
}

export interface CalendarSyncResponse {
  connection_id: string;
  imported_events: number;
  updated_events: number;
  deleted_events: number;
  analyzed_events: number;
  range_start: string;
  range_end: string;
}

export interface CalendarEvent {
  event_id: string;
  calendar_id: string;
  uid: string;
  occurrence_id: string;
  summary: string;
  description: string | null;
  location: string | null;
  start_at: string;
  end_at: string;
  time_zone: string;
  all_day: boolean;
  status: string;
  conflict_event_ids: string[];
  source_id: string | null;
  score?: number;
  ai_summary?: string;
  importance_reason?: string;
  next_step?: string;
}

export interface DailyCalendarLoad {
  date: string;
  event_count: number;
  total_minutes: number;
}

export interface CalendarEventsResponse {
  events: CalendarEvent[];
  daily_load: DailyCalendarLoad[];
  schedule_summary?: string;
  deadline_event_ids?: string[];
}


export type SemanticSourceType =
  | "email"
  | "synthetic"
  | "yandex_email"
  | "telegram"
  | "yandex_calendar"
  | "transcript_segment"
  | "meeting_minutes"
  | "meeting_decision"
  | "meeting_action_item";

export interface SemanticIndexResponse {
  mode: "incremental" | "rebuild";
  source_documents: number;
  indexed_documents: number;
  deleted_vectors: number;
  indexed_vectors: number;
  data_origin: DataOrigin;
}

export interface SemanticSearchHit {
  source_id: string;
  source_type: SemanticSourceType;
  title: string;
  snippet: string;
  score: number;
  source_timestamp: string;
  source_url: string | null;
  segment_id: string | null;
  start_time: number | null;
  end_time: number | null;
}

export interface SemanticSearchResponse {
  results: SemanticSearchHit[];
  data_origin: DataOrigin;
}


export interface AssistantCitation extends SemanticSearchHit {
  citation_id: string;
}

export interface AssistantChatResponse {
  conversation_id: string;
  answer: string;
  insufficient_context: boolean;
  citations: AssistantCitation[];
  follow_up_question: string | null;
  history_persisted: boolean;
  data_origin: DataOrigin;
}

export interface ConversationMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  citations: AssistantCitation[];
}

export interface Conversation {
  conversation_id: string;
  organization_id: string;
  owner_id: string;
  created_at: string;
  updated_at: string;
  messages: ConversationMessage[];
}

export interface ConversationSummary {
  conversation_id: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
}
