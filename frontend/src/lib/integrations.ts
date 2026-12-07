import { ApiError, NETWORK_ERROR_STATUS } from "./api";
import type { ErrorDetail, IntegrationState, IntegrationStatus } from "../types";
import { YANDEX_PROVIDER } from "../types";

const providerLabels: Record<string, string> = {
  [YANDEX_PROVIDER]: "Яндекс Почта",
  email: "Почта",
  synthetic: "Синтетический источник",
};

export function providerLabel(provider: string): string {
  return providerLabels[provider] ?? provider;
}

const statusLabels: Record<IntegrationState, string> = {
  NOT_CONFIGURED: "Не подключено",
  CONNECTED: "Подключено",
  DEGRADED: "Есть задержки",
  ERROR: "Ошибка",
};

/**
 * Human label for an integration status.
 *
 * For Yandex Mail `NOT_CONFIGURED` is returned both right after connect (credentials saved,
 * IMAP login not yet verified) and after revoke. The API does not tell these apart, so the
 * label stays neutral instead of claiming a successful connection.
 */
export function integrationStatusLabel(integration: Pick<IntegrationStatus, "provider" | "status">): string {
  if (integration.provider === YANDEX_PROVIDER && integration.status === "NOT_CONFIGURED") {
    return "Не подтверждено";
  }
  return statusLabels[integration.status] ?? integration.status;
}

export function statusTone(status: IntegrationState): "ok" | "warning" | "error" | "neutral" {
  switch (status) {
    case "CONNECTED":
      return "ok";
    case "DEGRADED":
      return "warning";
    case "ERROR":
      return "error";
    default:
      return "neutral";
  }
}

export function findYandexIntegration(integrations: IntegrationStatus[]): IntegrationStatus | null {
  return integrations.find((integration) => integration.provider === YANDEX_PROVIDER) ?? null;
}

const dateTime = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });

export function formatDateTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : dateTime.format(date);
}

export type IntegrationOperation = "load" | "connect" | "sync" | "revoke";

export interface FieldError {
  field: "email" | "password" | "folder" | "other";
  message: string;
}

export interface OperationErrorView {
  title: string;
  message: string;
  requestId?: string;
  fieldErrors: FieldError[];
  /** 401: the server session is gone and the user must sign in again. */
  sessionExpired: boolean;
}

const operationTitles: Record<IntegrationOperation, string> = {
  load: "Не удалось загрузить интеграции",
  connect: "Не удалось подключить Яндекс Почту",
  sync: "Синхронизация не выполнена",
  revoke: "Не удалось отключить Яндекс Почту",
};

// Exact backend messages from docs/API_CONTRACT.md; unknown messages fall back to generic text.
const serviceUnavailableMessages: Record<string, string> = {
  "LIVE AI is disabled.":
    "AI-анализ на сервере выключен, поэтому письма не обработаны. Обратитесь к администратору.",
  "Mailbox synchronization failed.":
    "Не удалось синхронизировать ящик: интеграция не подключена или была отключена, либо сервер IMAP недоступен. Подключите почту заново или повторите позже.",
  "Analysis provider could not produce a validated result.":
    "AI-провайдер не вернул проверенный результат. Повторите синхронизацию позже.",
  "Analysis workflow requires PostgreSQL.":
    "Сервер запущен без базы данных PostgreSQL, синхронизация недоступна.",
  "Credential storage is unavailable.":
    "Хранилище учетных данных недоступно. Повторите позже.",
};

function mapFieldErrors(details: ErrorDetail[] | undefined): FieldError[] {
  return (details ?? []).map((detail) => {
    const field = detail.field.split(".").pop();
    if (field === "email" || field === "password" || field === "folder") {
      return { field, message: detail.message };
    }
    return { field: "other", message: detail.message };
  });
}

function messageFor(operation: IntegrationOperation, error: ApiError): string {
  switch (error.status) {
    case NETWORK_ERROR_STATUS:
      return "Нет соединения с сервером. Проверьте сеть и повторите попытку.";
    case 400:
      return operation === "connect"
        ? "Сервер не принял настройки Яндекс Почты. Поддерживается только папка INBOX; если ошибка повторяется, сообщите администратору."
        : error.message;
    case 401:
      return "Сессия истекла. Войдите снова.";
    case 403:
      return error.code === "csrf_rejected"
        ? "Запрос отклонен защитой от подделки запросов. Обновите страницу и повторите действие."
        : "Недостаточно прав для этого действия.";
    case 422:
      return "Проверьте правильность заполнения полей.";
    case 429:
      return operation === "sync"
        ? "Достигнут лимит AI-анализа. Повторите синхронизацию позже."
        : "Слишком много запросов. Повторите позже.";
    case 500:
      return operation === "sync"
        ? "Внутренняя ошибка сервера во время синхронизации. Повторите позже; если ошибка повторится, сообщите код запроса."
        : "Внутренняя ошибка сервера. Повторите позже.";
    case 502:
      return operation === "sync"
        ? "Яндекс отклонил вход по IMAP. Проверьте адрес и пароль приложения, затем подключите почту заново. Доступ по IMAP должен быть разрешен в настройках Яндекс Почты."
        : "Внешний сервис отклонил запрос.";
    case 503:
      return serviceUnavailableMessages[error.message] ?? "Сервис временно недоступен. Повторите позже.";
    default:
      return error.message || "Неизвестная ошибка.";
  }
}

export function describeOperationError(operation: IntegrationOperation, reason: unknown): OperationErrorView {
  if (!(reason instanceof ApiError)) {
    return {
      title: operationTitles[operation],
      message: "Неизвестная ошибка. Повторите попытку.",
      fieldErrors: [],
      sessionExpired: false,
    };
  }
  return {
    title: operationTitles[operation],
    message: messageFor(operation, reason),
    requestId: reason.requestId,
    fieldErrors: reason.status === 422 ? mapFieldErrors(reason.details) : [],
    sessionExpired: reason.status === 401,
  };
}
