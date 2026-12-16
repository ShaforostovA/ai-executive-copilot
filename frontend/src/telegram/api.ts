import { postJson, request } from "../lib/api";
import type {
  Delivery,
  MockTelegramMessage,
  NotificationCapabilities,
  NotificationSettings,
  NotificationSettingsInput,
  TelegramLinkStatus,
  TelegramLinkToken,
  TestDeliveryResult,
} from "./types";

export const telegramApi = {
  linkStatus: () => request<TelegramLinkStatus>("/api/v1/telegram/link"),
  /** One-time token; shown once and never stored in browser storage. */
  createLinkToken: () =>
    request<TelegramLinkToken>("/api/v1/telegram/link-token", { method: "POST" }),
  confirmLink: () => request<TelegramLinkStatus>("/api/v1/telegram/link/confirm", { method: "POST" }),
  rejectLink: () => request<TelegramLinkStatus>("/api/v1/telegram/link/reject", { method: "POST" }),
  unlink: () => request<void>("/api/v1/telegram/link", { method: "DELETE" }),
  /** Local demo only (transport=mock): simulates `/start <token>` from a synthetic Telegram user. */
  mockStart: (token: string) =>
    postJson<{ reply: string }>("/api/v1/telegram/mock/start", {
      token,
      telegram_user_id: 100000001,
      username: "demo_user",
    }),
  mockMessages: () => request<MockTelegramMessage[]>("/api/v1/telegram/mock/messages?limit=10"),
};

export const notificationsApi = {
  settings: () => request<NotificationSettings>("/api/v1/notifications/settings"),
  saveSettings: (settings: NotificationSettingsInput) =>
    request<NotificationSettings>("/api/v1/notifications/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    }),
  mute: (durationMinutes: number) =>
    postJson<NotificationSettings>("/api/v1/notifications/mute", { duration_minutes: durationMinutes }),
  unmute: () => request<NotificationSettings>("/api/v1/notifications/mute", { method: "DELETE" }),
  capabilities: () => request<NotificationCapabilities>("/api/v1/notifications/capabilities"),
  deliveries: (limit = 20) =>
    request<Delivery[]>(`/api/v1/notifications/deliveries?limit=${encodeURIComponent(String(limit))}`),
  sendTest: () => request<TestDeliveryResult>("/api/v1/notifications/test", { method: "POST" }),
};
