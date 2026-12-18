import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useAuth } from "../auth/AuthContext";
import { api } from "../lib/api";
import { describeOperationError } from "../lib/integrations";
import type { OperationErrorView } from "../lib/integrations";
import type { IntegrationStatus } from "../types";
import { OperationError } from "./OperationError";

export const YANDEX_FOLDER = "INBOX";

interface YandexConnectFormProps {
  /** "replace" re-sends credentials for an existing connection (backend replaces them and resets the cursor). */
  mode: "connect" | "replace";
  disabled?: boolean;
  onConnected: (integration: IntegrationStatus) => void;
  onCancel?: () => void;
}

export function YandexConnectForm({ mode, disabled = false, onConnected, onCancel }: YandexConnectFormProps) {
  const { expireSession } = useAuth();
  const ids = useId();
  const [folders, setFolders] = useState([YANDEX_FOLDER]);
  const [available, setAvailable] = useState([YANDEX_FOLDER]);
  const [days, setDays] = useState(7);
  useEffect(() => {
    let active = true;
    api.folders().then((items) => {
      if (!active || !items.length) return;
      setAvailable(items);
      if (!items.includes(YANDEX_FOLDER)) setFolders([items[0]]);
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);
  const [email, setEmail] = useState("");
  // The application password lives only in this input's state until submit; it is never stored elsewhere.
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<OperationErrorView | null>(null);
  const inFlight = useRef(false);

  const emailError = error?.fieldErrors.find((item) => item.field === "email")?.message;
  const passwordError = error?.fieldErrors.find((item) => item.field === "password")?.message;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || disabled) return;
    inFlight.current = true;
    const secret = password;
    setPassword("");
    setSubmitting(true);
    setError(null);
    try {
      const response = await api.connectYandex({ email: email.trim(), password: secret, folder: folders[0], folders, initial_days: days });
      setEmail("");
      onConnected(response.integration);
    } catch (reason) {
      const view = describeOperationError("connect", reason);
      if (view.sessionExpired) {
        expireSession();
        return;
      }
      setError(view);
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  }

  const busy = submitting || disabled;

  return (
    <form className="connect-form" onSubmit={submit} aria-describedby={`${ids}-intro`}>
      <p className="muted" id={`${ids}-intro`}>
        {mode === "connect"
          ? "Укажите адрес Яндекс Почты и пароль приложения. Доступ только на чтение папки «Входящие»."
          : "Новый пароль приложения заменит сохраненный, а синхронизация начнется заново с текущего состояния ящика."}
      </p>
      <div className="field">
        <label htmlFor={`${ids}-email`}>Адрес Яндекс Почты</label>
        <input
          id={`${ids}-email`}
          name="yandex-email"
          type="email"
          inputMode="email"
          autoComplete="email"
          spellCheck={false}
          placeholder="name@yandex.ru"
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          aria-invalid={emailError ? true : undefined}
          aria-describedby={emailError ? `${ids}-email-error` : undefined}
          disabled={busy}
          required
          minLength={3}
          maxLength={320}
        />
        {emailError ? <p className="field-error" id={`${ids}-email-error`}>{emailError}</p> : null}
      </div>
      <div className="field">
        <label htmlFor={`${ids}-password`}>Пароль приложения</label>
        <input
          id={`${ids}-password`}
          name="yandex-app-password"
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-invalid={passwordError ? true : undefined}
          aria-describedby={`${ids}-password-hint${passwordError ? ` ${ids}-password-error` : ""}`}
          disabled={busy}
          required
        />
        <p className="field-hint" id={`${ids}-password-hint`}>
          Не основной пароль аккаунта. Создайте отдельный пароль приложения для почты в Яндекс ID
          (раздел «Безопасность» → «Пароли приложений») и разрешите доступ по IMAP в настройках почты.
        </p>
        {passwordError ? <p className="field-error" id={`${ids}-password-error`}>{passwordError}</p> : null}
      </div>
      <label>Папки (только чтение)
        <select multiple={available.length > 1} value={available.length > 1 ? folders : folders[0]} required disabled={busy}
          onChange={(e) => setFolders(Array.from(e.target.selectedOptions, (option) => option.value))}>
          {available.map((folder) => <option key={folder}>{folder}</option>)}
        </select>
      </label>
      <label>Начальный импорт за последние дни
        <input type="number" min={1} max={365} value={days} required disabled={busy}
          onChange={(event) => setDays(Number(event.target.value))} />
      </label>
      {error ? <OperationError error={error} /> : null}
      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={busy}>
          {submitting ? "Сохраняем…" : mode === "connect" ? "Подключить" : "Сохранить новый пароль"}
        </button>
        {onCancel ? (
          <button className="button button-secondary" type="button" onClick={onCancel} disabled={submitting}>
            Отмена
          </button>
        ) : null}
      </div>
    </form>
  );
}
