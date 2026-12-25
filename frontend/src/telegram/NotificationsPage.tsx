import {TimeZonePicker} from "../components/TimeZonePicker";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { OperationError } from "../components/OperationError";
import { LoadingState } from "../components/States";
import { formatDateTime } from "../lib/integrations";
import type { OperationErrorView } from "../lib/integrations";
import { notificationsApi, telegramApi } from "./api";
import {
  DELIVERY_ERROR_LABELS,
  categoryLabel,
  deliveryStatus,
  describeTelegramError,
} from "./labels";
import type { TelegramOperation } from "./labels";
import type {
  ContentMode,
  Delivery,
  NotificationCapabilities,
  NotificationSettings,
  NotificationSettingsInput,
  TelegramLinkStatus,
} from "./types";
import "./telegram.css";

const CATEGORY_FIELDS: Array<{
  field: keyof NotificationSettingsInput;
  label: string;
  hint: string;
  categories: string[];
}> = [
  { field: "urgent_enabled", label: "Срочные письма", hint: "Оценка важности от 80", categories: ["URGENT_EMAIL"] },
  { field: "email_enabled", label: "Важные письма", hint: "Не ниже минимальной оценки", categories: ["IMPORTANT_EVENT"] },
  { field: "meetings_enabled", label: "Встречи и конфликты расписания", hint: "Календарь, готовность протоколов, важные встречи и пересечения", categories: ["MEETING", "MEETING_READY", "IMPORTANT_MEETING", "SCHEDULE_CONFLICT"] },
  { field: "deadlines_enabled", label: "Напоминания о дедлайнах", hint: "Явные сроки из писем за 24 и 2 часа; события календаря со сроком", categories: ["DEADLINE", "EMAIL_DEADLINE"] },
  { field: "integration_errors_enabled", label: "Ошибки интеграций", hint: "Не чаще раза в день на интеграцию", categories: ["INTEGRATION_ERROR"] },
];

const CONTENT_MODES: Array<{ value: ContentMode; label: string; hint: string }> = [
  { value: "MINIMAL", label: "Минимальный", hint: "Категория, оценка, время и ссылка. Без содержания писем и названий встреч." },
  { value: "STANDARD", label: "Стандартный", hint: "Добавляет AI-резюме, предложенное действие и названия встреч." },
  { value: "EXTENDED", label: "Расширенный", hint: "Также тема письма, причина важности и место встречи. Полный текст письма и описание встречи не отправляются никогда." },
];

const MUTE_OPTIONS = [
  { minutes: 60, label: "1 час" },
  { minutes: 240, label: "4 часа" },
  { minutes: 480, label: "8 часов" },
  { minutes: 1440, label: "сутки" },
];

function deliveryDetails(item: Delivery, zone: string): string {
  return [
    item.sent_at ? `доставлено ${formatDateTime(item.sent_at, zone)}` : null,
    item.last_error ? DELIVERY_ERROR_LABELS[item.last_error] ?? "Не удалось доставить уведомление" : null,
    item.next_attempt_at ? `следующая попытка ${formatDateTime(item.next_attempt_at, zone)}` : null,
    item.attempts > 1 ? `попыток: ${item.attempts}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function isMuted(settings: NotificationSettings): boolean {
  return settings.muted_until !== null && new Date(settings.muted_until).getTime() > Date.now();
}

function toInput(settings: NotificationSettings): NotificationSettingsInput {
  const { muted_until: _ignored, ...rest } = settings;
  void _ignored;
  return rest;
}

export function NotificationsPage() {
  const { expireSession } = useAuth();
  const [saved, setSaved] = useState<NotificationSettings | null>(null);
  const [form, setForm] = useState<NotificationSettingsInput | null>(null);
  const [capabilities, setCapabilities] = useState<NotificationCapabilities | null>(null);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [link, setLink] = useState<TelegramLinkStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<TelegramOperation | "history" | null>(null);
  const [error, setError] = useState<OperationErrorView | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [muted, setMuted] = useState(false);

  const fail = useCallback((operation: TelegramOperation, reason: unknown) => {
    const view = describeTelegramError(operation, reason);
    if (view.sessionExpired) {
      expireSession();
      return;
    }
    setError(view);
  }, [expireSession]);

  const loadHistory = useCallback(async () => {
    setDeliveries(await notificationsApi.deliveries(20));
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([
      notificationsApi.settings(),
      notificationsApi.capabilities(),
      notificationsApi.deliveries(20),
      telegramApi.linkStatus(),
    ])
      .then(([settings, caps, history, linkStatus]) => {
        if (!active) return;
        setSaved(settings);
        setMuted(isMuted(settings));
        setForm(toInput(settings));
        setCapabilities(caps);
        setDeliveries(history);
        setLink(linkStatus);
      })
      .catch((reason: unknown) => {
        if (active) fail("load", reason);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [fail]);

  const availability = useMemo(() => {
    const map = new Map<string, { available: boolean; reason: string | null }>();
    capabilities?.categories.forEach((item) => map.set(item.category, item));
    return map;
  }, [capabilities]);

  const dirty = useMemo(
    () => saved !== null && form !== null && JSON.stringify(toInput(saved)) !== JSON.stringify(form),
    [saved, form],
  );

  function update<K extends keyof NotificationSettingsInput>(key: K, value: NotificationSettingsInput[K]) {
    setForm((current) => (current ? { ...current, [key]: value } : current));
    setNotice(null);
  }

  async function run(operation: TelegramOperation | "history", action: () => Promise<void>) {
    if (busy) return;
    setBusy(operation);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (reason) {
      fail(operation === "history" ? "load" : operation, reason);
    } finally {
      setBusy(null);
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!form) return;
    await run("settings", async () => {
      const next = await notificationsApi.saveSettings(form);
      setSaved(next);
      setForm(toInput(next));
      setNotice("Настройки сохранены.");
    });
  }

  const mute = (minutes: number) => run("mute", async () => {
    const next = await notificationsApi.mute(minutes);
    setSaved(next);
    setMuted(isMuted(next));
    setNotice("Уведомления временно отключены.");
  });

  const unmute = () => run("mute", async () => {
    const next = await notificationsApi.unmute();
    setSaved(next);
    setMuted(isMuted(next));
    setNotice("Уведомления снова включены.");
  });

  const sendTest = () => run("test", async () => {
    const result = await notificationsApi.sendTest();
    setNotice(`Тестовое уведомление: ${deliveryStatus(result.status).label.toLowerCase()}.`);
    await loadHistory();
  });

  if (loading) return <LoadingState label="Загружаем настройки уведомлений…" />;
  if (!form || !saved) {
    return (
      <div className="notifications-page">
        {error ? <OperationError error={error} /> : null}
      </div>
    );
  }

  const linked = link?.status === "ACTIVE";
  const disabled = busy !== null;
  const leadInvalid =
    !Number.isInteger(form.meeting_lead_minutes) || form.meeting_lead_minutes < 5 || form.meeting_lead_minutes > 240;

  return (
    <div className="notifications-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Telegram</p>
          <h1>Уведомления</h1>
          {new URLSearchParams(location.search).get("setup")==="wizard"&&<Link to="/settings?tab=wizard">Вернуться в мастер настройки</Link>}
        </div>
      </div>

      {!linked ? (
        <div className="notice notice-warning">
          <p>
            Telegram еще не подключен — настройки сохранятся и начнут действовать после подключения.{" "}
            <Link to="/integrations">Подключить Telegram</Link>
          </p>
        </div>
      ) : null}
      {error ? <OperationError error={error} /> : null}
      {notice ? <div className="notice notice-success" role="status">{notice}</div> : null}

      <section className="integration-card" aria-labelledby="mute-heading">
        <h2 id="mute-heading">Без уведомлений</h2>
        <p data-testid="mute-state">
          {muted
            ? `Уведомления отключены до ${formatDateTime(saved.muted_until!, saved.timezone)}. Они не потеряются и придут после окончания паузы.`
            : "Уведомления включены."}
        </p>
        <div className="integration-actions">
          {MUTE_OPTIONS.map((option) => (
            <button key={option.minutes} className="button button-secondary button-small" type="button"
              onClick={() => void mute(option.minutes)} disabled={disabled}>
              Отключить на {option.label}
            </button>
          ))}
          {muted ? (
            <button className="button button-primary button-small" type="button" onClick={() => void unmute()} disabled={disabled}>
              Включить уведомления
            </button>
          ) : null}
        </div>
      </section>

      <form className="settings-form" onSubmit={(event) => void save(event)} aria-label="Настройки уведомлений">
        <fieldset className="settings-group">
          <legend>Категории</legend>
          {CATEGORY_FIELDS.map((item) => {
            const unavailable = item.categories
              .map((category) => availability.get(category))
              .find((value) => value && !value.available);
            return (
              <label className="check-row" key={item.field}>
                <input
                  type="checkbox"
                  checked={Boolean(form[item.field])}
                  onChange={(event) => update(item.field, event.target.checked as never)}
                  disabled={disabled}
                />
                <span>
                  {item.label}
                  <small>{unavailable ? `Пока недоступно: ${unavailable.reason}` : item.hint}</small>
                </span>
              </label>
            );
          })}
          <div className="field">
            <label htmlFor="meeting-lead">Напоминать о встрече за, минут</label>
            <input id="meeting-lead" type="number" min={5} max={240} step={5} value={Number.isNaN(form.meeting_lead_minutes) ? "" : form.meeting_lead_minutes}
              onChange={(event) => update("meeting_lead_minutes", event.target.valueAsNumber)}
              disabled={disabled || !form.meetings_enabled} aria-describedby={leadInvalid ? "meeting-lead-error" : undefined} />
            {leadInvalid ? (
              <p className="field-error" id="meeting-lead-error" role="alert">Укажите от 5 до 240 минут.</p>
            ) : null}
          </div>
          <div className="field">
            <label htmlFor="min-score">Минимальная оценка важности: {form.min_score}</label>
            <input id="min-score" type="range" min={0} max={100} step={5} value={form.min_score}
              onChange={(event) => update("min_score", Number(event.target.value))} disabled={disabled} />
          </div>
        </fieldset>

        <fieldset className="settings-group">
          <legend>Объем информации в Telegram</legend>
          <div className="mode-options">
            {CONTENT_MODES.map((mode) => (
              <label className="check-row" key={mode.value}>
                <input type="radio" name="content-mode" value={mode.value} checked={form.content_mode === mode.value}
                  onChange={() => update("content_mode", mode.value)} disabled={disabled} />
                <span>
                  {mode.label}
                  <small>{mode.hint}</small>
                </span>
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset className="settings-group">
          <legend>Дайджесты и часовой пояс</legend>
          <TimeZonePicker value={form.timezone} onChange={zone=>update("timezone",zone)} disabled={disabled}/>
          <p className="muted">Расписание действует в этом часовом поясе. Рабочие дни задаются в общих настройках.</p>
          <div className="digest-row">
            <label className="check-row">
              <input type="checkbox" checked={form.morning_digest_enabled}
                onChange={(event) => update("morning_digest_enabled", event.target.checked)} disabled={disabled} />
              <span>Утренний дайджест</span>
            </label>
            <div className="field">
              <label htmlFor="morning-time">Время дайджеста</label>
              <input id="morning-time" type="time" value={form.morning_digest_time} required
                onChange={(event) => update("morning_digest_time", event.target.value)} disabled={disabled || !form.morning_digest_enabled} />
            </div>
          </div>
          <div className="digest-row">
            <label className="check-row">
              <input type="checkbox" checked={form.evening_summary_enabled}
                onChange={(event) => update("evening_summary_enabled", event.target.checked)} disabled={disabled} />
              <span>Вечерняя сводка</span>
            </label>
            <div className="field">
              <label htmlFor="evening-time">Время сводки</label>
              <input id="evening-time" type="time" value={form.evening_summary_time} required
                onChange={(event) => update("evening_summary_time", event.target.value)} disabled={disabled || !form.evening_summary_enabled} />
            </div>
          </div>
          <p className="field-hint">Дайджесты строятся из уже проанализированных писем, без дополнительных запросов к AI.</p>
        </fieldset>

        <fieldset className="settings-group">
          <legend>Период тишины</legend>
          <label className="check-row">
            <input type="checkbox" checked={form.quiet_hours_enabled}
              onChange={(event) => update("quiet_hours_enabled", event.target.checked)} disabled={disabled} />
            <span>
              Не присылать уведомления ночью
              <small>Уведомления будут отложены до конца периода</small>
            </span>
          </label>
          <div className="inline-fields">
            <div className="field">
              <label htmlFor="quiet-start">С</label>
              <input id="quiet-start" type="time" value={form.quiet_start} required
                onChange={(event) => update("quiet_start", event.target.value)} disabled={disabled || !form.quiet_hours_enabled} />
            </div>
            <div className="field">
              <label htmlFor="quiet-end">До</label>
              <input id="quiet-end" type="time" value={form.quiet_end} required
                onChange={(event) => update("quiet_end", event.target.value)} disabled={disabled || !form.quiet_hours_enabled} />
            </div>
          </div>
          {form.quiet_hours_enabled && form.quiet_start === form.quiet_end ? (
            <p className="field-error" role="alert">Начало и конец периода тишины должны отличаться.</p>
          ) : null}
        </fieldset>

        <div className="sticky-actions">
          <button className="button button-primary" type="submit"
            disabled={disabled || !dirty || leadInvalid || (form.quiet_hours_enabled && form.quiet_start === form.quiet_end)}>
            {busy === "settings" ? "Сохраняем…" : "Сохранить настройки"}
          </button>
          {dirty ? <span className="muted small">Есть несохраненные изменения</span> : null}
        </div>
      </form>

      <section className="integration-card" aria-labelledby="history-heading">
        <div className="integration-card-header">
          <h2 id="history-heading">История доставки</h2>
          <div className="integration-actions">
            {linked && capabilities?.test_delivery ? (
              <button className="button button-secondary button-small" type="button" onClick={() => void sendTest()} disabled={disabled}>
                {busy === "test" ? "Отправляем…" : "Тестовое уведомление"}
              </button>
            ) : null}
            <button className="button button-secondary button-small" type="button"
              onClick={() => void run("history", loadHistory)} disabled={disabled}>
              Обновить
            </button>
          </div>
        </div>
        {deliveries.length === 0 ? (
          <p className="muted">Уведомлений пока не было.</p>
        ) : (
          <table className="delivery-table">
            <thead>
              <tr><th>Создано</th><th>Категория</th><th>Статус</th><th>Подробности</th></tr>
            </thead>
            <tbody>
              {deliveries.map((item) => {
                const status = deliveryStatus(item.status);
                return (
                  <tr key={item.notification_id}>
                    <td>{formatDateTime(item.created_at, saved.timezone)}</td>
                    <td>{categoryLabel(item.category)}</td>
                    <td><span className={`status-pill status-${status.tone}`}>{status.label}</span></td>
                    <td className="small">{deliveryDetails(item, saved.timezone) || "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
