import { ApiError, NETWORK_ERROR_STATUS } from "../lib/api";
import type { OperationErrorView } from "../lib/integrations";

export const CATEGORY_LABELS: Record<string, string> = {
  URGENT_EMAIL: "Срочное письмо",
  IMPORTANT_EVENT: "Важное событие",
  DEADLINE: "Дедлайн в календаре",
  EMAIL_DEADLINE: "Срок из письма",
  IMPORTANT_MEETING: "Важная встреча",
  MEETING: "Скорая встреча",
  MEETING_READY: "Протокол встречи готов",
  SCHEDULE_CONFLICT: "Конфликт расписания",
  MORNING_DIGEST: "Утренний дайджест",
  EVENING_SUMMARY: "Вечерняя сводка",
  INTEGRATION_ERROR: "Ошибка интеграции",
  TEST: "Тестовое",
};

export const DELIVERY_STATUS_LABELS: Record<string, { label: string; tone: "ok" | "warning" | "error" | "neutral" }> = {
  PENDING: { label: "В очереди", tone: "neutral" },
  DEFERRED: { label: "Отложено", tone: "warning" },
  SENDING: { label: "Отправляется", tone: "neutral" },
  RETRY: { label: "Повтор", tone: "warning" },
  SENT: { label: "Доставлено", tone: "ok" },
  FAILED: { label: "Ошибка", tone: "error" },
  CANCELLED: { label: "Отменено", tone: "neutral" },
  SKIPPED: { label: "Пропущено", tone: "neutral" },
};

export const DELIVERY_ERROR_LABELS: Record<string, string> = {
  rate_limited: "лимит Telegram, повтор позже",
  source_changed: "событие изменено или отменено",
  source_unavailable: "календарь временно недоступен, повтор позже",
  expired: "событие уже началось",
  network: "сетевая ошибка",
  telegram_unavailable: "Telegram недоступен",
  forbidden: "бот заблокирован пользователем",
  bad_request: "Telegram отклонил сообщение",
  not_linked: "Telegram отключен",
  disabled_by_settings: "отключено в настройках",
  unknown: "неизвестная ошибка",
};

export function categoryLabel(category: string): string {
  return CATEGORY_LABELS[category] ?? category;
}

export function deliveryStatus(status: string) {
  return DELIVERY_STATUS_LABELS[status] ?? { label: status, tone: "neutral" as const };
}

export type TelegramOperation = "load" | "token" | "confirm" | "reject" | "unlink" | "test" | "settings" | "mute" | "mock";

const TITLES: Record<TelegramOperation, string> = {
  load: "Не удалось загрузить данные Telegram",
  token: "Не удалось создать ссылку подключения",
  confirm: "Не удалось подтвердить подключение",
  reject: "Не удалось отклонить запрос",
  unlink: "Не удалось отключить Telegram",
  test: "Тестовое уведомление не отправлено",
  settings: "Настройки не сохранены",
  mute: "Не удалось изменить режим без уведомлений",
  mock: "Имитация Telegram не выполнена",
};

function message(operation: TelegramOperation, error: ApiError): string {
  if (error.status === NETWORK_ERROR_STATUS) return "Нет соединения с сервером. Проверьте сеть и повторите.";
  if (error.status === 401) return "Сессия истекла. Войдите снова.";
  if (error.status === 403) {
    if(error.code==="module_disabled")return error.message;
    return error.code === "csrf_rejected"
      ? "Запрос отклонен защитой от подделки запросов. Обновите страницу."
      : "Недостаточно прав для этого действия.";
  }
  if (error.status === 409) {
    if (operation === "confirm") return "Запрос на подключение не найден или истек. Создайте новую ссылку.";
    if (operation === "test") return "Сначала подключите и подтвердите Telegram.";
  }
  if (error.status === 422) return "Проверьте правильность заполнения полей.";
  if (error.status === 429) return "Слишком много запросов. Подождите минуту и повторите.";
  if (error.status === 503) return "Telegram-интеграция выключена на сервере. Обратитесь к администратору.";
  if (error.status >= 500) return "Внутренняя ошибка сервера. Повторите позже.";
  return error.message || "Неизвестная ошибка.";
}

export function describeTelegramError(operation: TelegramOperation, reason: unknown): OperationErrorView {
  if (!(reason instanceof ApiError)) {
    return { title: TITLES[operation], message: "Неизвестная ошибка. Повторите попытку.", fieldErrors: [], sessionExpired: false };
  }
  return {
    title: TITLES[operation],
    message: message(operation, reason),
    requestId: reason.requestId,
    fieldErrors: [],
    sessionExpired: reason.status === 401,
  };
}
