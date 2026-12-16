/** RC5 Telegram and notification API types (docs/TELEGRAM_API_CONTRACT.md). */

export type TelegramTransportMode = "disabled" | "mock" | "live";
export type TelegramLinkState = "NOT_LINKED" | "PENDING" | "ACTIVE";

export interface TelegramLinkStatus {
  status: TelegramLinkState | string;
  transport: TelegramTransportMode | string;
  bot_username: string | null;
  telegram_username: string | null;
  telegram_user_hint: string | null;
  requested_at: string | null;
  pending_expires_at: string | null;
  linked_at: string | null;
}

export interface TelegramLinkToken {
  token: string;
  deep_link: string | null;
  command: string;
  expires_at: string;
}

export type ContentMode = "MINIMAL" | "STANDARD" | "EXTENDED";

export interface NotificationSettingsInput {
  urgent_enabled: boolean;
  email_enabled: boolean;
  meetings_enabled: boolean;
  deadlines_enabled: boolean;
  integration_errors_enabled: boolean;
  morning_digest_enabled: boolean;
  morning_digest_time: string;
  evening_summary_enabled: boolean;
  evening_summary_time: string;
  timezone: string;
  quiet_hours_enabled: boolean;
  quiet_start: string;
  quiet_end: string;
  min_score: number;
  /** Upcoming-meeting reminder lead time, 5–240 minutes. */
  meeting_lead_minutes: number;
  content_mode: ContentMode;
}

export interface NotificationSettings extends NotificationSettingsInput {
  muted_until: string | null;
}

export type NotificationCategory =
  | "URGENT_EMAIL"
  | "IMPORTANT_EVENT"
  | "DEADLINE"
  | "EMAIL_DEADLINE"
  | "IMPORTANT_MEETING"
  | "MEETING"
  | "MEETING_READY"
  | "SCHEDULE_CONFLICT"
  | "MORNING_DIGEST"
  | "EVENING_SUMMARY"
  | "INTEGRATION_ERROR"
  | "TEST";

export interface NotificationCapabilities {
  timezones: Array<{ id: string; label: string }>;
  categories: Array<{ category: NotificationCategory | string; available: boolean; reason: string | null }>;
  test_delivery: boolean;
}

export type DeliveryStatus =
  | "PENDING"
  | "DEFERRED"
  | "SENDING"
  | "RETRY"
  | "SENT"
  | "FAILED"
  | "CANCELLED"
  | "SKIPPED";

export interface Delivery {
  notification_id: string;
  category: NotificationCategory | string;
  status: DeliveryStatus | string;
  attempts: number;
  created_at: string;
  sent_at: string | null;
  next_attempt_at: string | null;
  last_error: string | null;
}

export interface TestDeliveryResult {
  notification_id: string;
  status: DeliveryStatus | string;
}

export interface MockTelegramMessage {
  message_id: number;
  text: string;
  sent_at: string;
}
