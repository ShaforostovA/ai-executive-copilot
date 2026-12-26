import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { ApiError, api } from "../lib/api";
import { formatDateTime, integrationStatusLabel } from "../lib/integrations";
import type {
  CalendarCollection,
  CalendarSchedulerStatus,
  CalendarSyncResponse,
  IntegrationStatus,
} from "../types";

export function YandexCalendarIntegration({
  integration: initialIntegration, onChanged,
}: {
  onChanged?: () => void;
  integration?: IntegrationStatus;
}) {
  const auth = useAuth();
  const [integration, setIntegration] = useState(initialIntegration);
  const [calendars, setCalendars] = useState<CalendarCollection[]>([]);
  const [selection, setSelection] = useState<Set<string>>(new Set());
  const [scheduler, setScheduler] = useState<CalendarSchedulerStatus | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [editing, setEditing] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [operation, setOperation] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    api.calendarScheduler().then(setScheduler).catch(() => undefined);
  }, []);

  function handleError(reason: unknown) {
    if (reason instanceof ApiError && reason.status === 401) {
      auth.expireSession();
      return;
    }
    if(reason instanceof ApiError){
      if(reason.code==="module_disabled"){setError(reason.message);return;}
      const messages:Record<number,string>={
        400:"Проверьте адрес и выбранные календари.",
        403:reason.code==="csrf_rejected"?"Запрос отклонён защитой. Обновите страницу.":"Недостаточно прав для изменения календаря.",
        422:"Проверьте параметры подключения.",
        429:"Достигнут лимит запросов. Повторите позже.",
        502:"Яндекс отклонил вход. Проверьте адрес и пароль приложения для Календаря.",
        503:"Календарь недоступен. Проверьте подключение CalDAV и состояние сервера."
      };
      setError(messages[reason.status]??"Не удалось выполнить операцию календаря.");
      return;
    }
    setError("Нет ответа сервера. Проверьте соединение и повторите попытку.");
  }

  async function loadCalendars() {
    const result = await api.calendars();
    setCalendars(result.calendars);
    setSelection(new Set(result.calendars.filter((item) => item.selected).map((item) => item.calendar_id)));
  }

  async function run(name: string, action: () => Promise<void>) {
    if (operation) return;
    setOperation(name);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (reason) {
      handleError(reason);
    } finally {
      setOperation(null);
      onChanged?.();
    }
  }

  async function connect() {
    await run("connect", async () => {
      const response = await api.connectCalendar({ email, password });
      setIntegration(response.integration);
      setPassword("");
      setEditing(false);
      setNotice("Учетные данные календаря сохранены. Проверка CalDAV еще не выполнялась.");
    });
  }

  async function verify() {
    await run("verify", async () => {
      const response = await api.verifyCalendar();
      setIntegration(response.integration);
      await loadCalendars();
      setNotice("Подключение к Яндекс Календарю подтверждено без AI-анализа.");
    });
  }

  async function saveSelection() {
    await run("selection", async () => {
      const response = await api.selectCalendars(Array.from(selection));
      setCalendars(response.calendars);
      setNotice("Выбор календарей сохранен.");
    });
  }

  async function sync() {
    await run("sync", async () => {
      const result: CalendarSyncResponse = await api.syncCalendar();
      setNotice(
        `Синхронизация завершена: новых ${result.imported_events}, обновлено ${result.updated_events}, удалено ${result.deleted_events}, AI-анализов ${result.analyzed_events}.`,
      );
    });
  }

  async function revoke() {
    await run("revoke", async () => {
      await api.revokeCalendar();
      setIntegration((current) => current ? {
        ...current,
        status: "NOT_CONFIGURED",
        credentials_configured: false,
        last_sync_at: null,
      } : current);
      setCalendars([]);
      setSelection(new Set());
      setConfirmRevoke(false);
      setNotice("Яндекс Календарь отключен. Пароль приложения удален с сервера.");
    });
  }

  const hasCredentials = integration?.credentials_configured === true;
  const showForm = !hasCredentials || editing;
  const busy = operation !== null;
  const status = hasCredentials && integration?.status === "NOT_CONFIGURED"
    ? "Ожидает проверки"
    : integration ? integrationStatusLabel(integration) : "Не подключено";

  return (
    <article className="integration-card" aria-labelledby="calendar-integration-heading" aria-busy={busy || undefined}>
      <header className="integration-card-header">
        <div>
          <h2 id="calendar-integration-heading">Яндекс Календарь</h2>
          <p className="muted">Чтение через CalDAV · выбор календарей, события и проверка конфликтов.</p>
        </div>
        <span className={`status-pill ${hasCredentials && integration?.status === "CONNECTED" ? "status-ok" : "status-neutral"}`}>
          {status}
        </span>
      </header>

      {integration ? (
        <dl className="integration-facts">
          <div><dt>Последняя синхронизация</dt><dd>{integration.last_sync_at ? formatDateTime(integration.last_sync_at) : "еще не выполнялась"}</dd></div>
          <div><dt>Фоновая синхронизация</dt><dd>{scheduler?.active ? `Включена, каждые ${scheduler.interval_seconds} сек.` : "Выключена"}</dd></div>
          <div><dt>Комментарий сервера</dt><dd>{integration.detail}</dd></div>
        </dl>
      ) : null}

      {hasCredentials ? (
        <div className="integration-actions">
          <button className="button button-secondary" type="button" disabled={busy} onClick={() => void verify()}>
            {operation === "verify" ? "Проверка…" : "Проверить CalDAV"}
          </button>
          <button className="button button-secondary" type="button" disabled={busy} onClick={() => setEditing(!editing)}>
            Обновить пароль календаря
          </button>
          <button className="button button-danger-outline" type="button" disabled={busy} onClick={() => setConfirmRevoke(true)}>
            Отключить календарь
          </button>
        </div>
      ) : null}

      {showForm ? (
        <form className="connect-form" onSubmit={(event) => { event.preventDefault(); void connect(); }}>
          <div className="field">
            <label htmlFor="calendar-email">Email Яндекс ID</label>
            <input id="calendar-email" type="email" required autoComplete="username" value={email} onChange={(event) => setEmail(event.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="calendar-password">Пароль приложения календаря</label>
            <input id="calendar-password" type="password" required autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} />
            <span className="field-hint">Отдельный пароль типа Calendar. Не сохраняется в браузере.</span>
          </div>
          <div className="form-actions">
            <button className="button button-primary" type="submit" disabled={busy}>
              {operation === "connect" ? "Подключение…" : hasCredentials ? "Сохранить новый пароль" : "Подключить календарь"}
            </button>
            {editing ? <button className="button button-secondary" type="button" onClick={() => setEditing(false)}>Отмена</button> : null}
          </div>
        </form>
      ) : null}

      {calendars.length > 0 ? (
        <fieldset className="calendar-selection" disabled={busy}>
          <legend>Календари для синхронизации</legend>
          {calendars.map((calendar) => (
            <label key={calendar.calendar_id}>
              <input
                type="checkbox"
                checked={selection.has(calendar.calendar_id)}
                onChange={() => setSelection((current) => {
                  const next = new Set(current);
                  if (next.has(calendar.calendar_id)) next.delete(calendar.calendar_id);
                  else next.add(calendar.calendar_id);
                  return next;
                })}
              />
              {calendar.name}
            </label>
          ))}
          <button className="button button-secondary button-small" type="button" onClick={() => void saveSelection()}>
            {operation === "selection" ? "Сохранение…" : "Сохранить выбор"}
          </button>
          <button className="button button-primary" type="button" onClick={() => void sync()}>
            {operation === "sync" ? "Синхронизация…" : "Синхронизировать календарь"}
          </button>
        </fieldset>
      ) : null}

      {error ? <div className="notice notice-error" role="alert">{error}</div> : null}
      {notice ? <div className="notice notice-success" role="status">{notice}</div> : null}
      <div className="integration-actions">
        <Link to="/calendar">Открыть календарь</Link>
        <Link to="/">К общим приоритетам</Link>
      </div>

      {confirmRevoke ? (
        <div className="confirm-panel" role="group" aria-labelledby="calendar-revoke-heading">
          <h3 id="calendar-revoke-heading">Отключить Яндекс Календарь?</h3>
          <p>Сервер удалит пароль и остановит синхронизацию. Импортированные события сохранятся локально.</p>
          <div className="form-actions">
            <button className="button button-danger" type="button" disabled={busy} onClick={() => void revoke()}>Да, отключить календарь</button>
            <button className="button button-secondary" type="button" onClick={() => setConfirmRevoke(false)}>Отмена</button>
          </div>
        </div>
      ) : null}
    </article>
  );
}
