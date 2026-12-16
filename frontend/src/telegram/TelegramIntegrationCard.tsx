import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { OperationError } from "../components/OperationError";
import { formatDateTime } from "../lib/integrations";
import type { OperationErrorView } from "../lib/integrations";
import { telegramApi, notificationsApi } from "./api";
import { deliveryStatus, describeTelegramError } from "./labels";
import type { TelegramOperation } from "./labels";
import type { MockTelegramMessage, TelegramLinkStatus, TelegramLinkToken } from "./types";
import "./telegram.css";

interface TelegramIntegrationCardProps {
  /** How often to re-check the link status while a one-time link is open. */
  pollIntervalMs?: number;
}

function stripHtml(value: string): string {
  return value
    .replace(/<[^>]+>/g, "")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&");
}

export function TelegramIntegrationCard({ pollIntervalMs = 4000 }: TelegramIntegrationCardProps) {
  const { expireSession } = useAuth();
  const [status, setStatus] = useState<TelegramLinkStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<TelegramOperation | null>(null);
  const [error, setError] = useState<OperationErrorView | null>(null);
  // The one-time token lives only in memory and disappears once the link moves on.
  const [token, setToken] = useState<TelegramLinkToken | null>(null);
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmUnlink, setConfirmUnlink] = useState(false);
  const [mockReply, setMockReply] = useState<string | null>(null);
  const [mockMessages, setMockMessages] = useState<MockTelegramMessage[]>([]);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const fail = useCallback((operation: TelegramOperation, reason: unknown) => {
    const view = describeTelegramError(operation, reason);
    if (view.sessionExpired) {
      expireSession();
      return;
    }
    if (mounted.current) setError(view);
  }, [expireSession]);

  const refreshMock = useCallback(async (current: TelegramLinkStatus) => {
    if (current.transport !== "mock" || current.status !== "ACTIVE") return;
    try {
      const messages = await telegramApi.mockMessages();
      if (mounted.current) setMockMessages(messages);
    } catch {
      /* demo helper only: ignore */
    }
  }, []);

  const load = useCallback(async () => {
    try {
      const next = await telegramApi.linkStatus();
      if (!mounted.current) return;
      setStatus(next);
      if (next.status !== "NOT_LINKED") setToken(null);
      await refreshMock(next);
    } catch (reason) {
      fail("load", reason);
    } finally {
      if (mounted.current) setLoading(false);
    }
  }, [fail, refreshMock]);

  useEffect(() => {
    let active = true;
    telegramApi
      .linkStatus()
      .then(async (next) => {
        if (!active) return;
        setStatus(next);
        await refreshMock(next);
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
  }, [fail, refreshMock]);

  // While a one-time link is open, check whether Telegram has sent /start.
  useEffect(() => {
    if (!token || status?.status !== "NOT_LINKED") return undefined;
    const timer = window.setInterval(() => {
      if (new Date(token.expires_at).getTime() <= Date.now()) {
        setToken(null);
        setNotice("Срок действия ссылки истек. Создайте новую.");
        return;
      }
      void load();
    }, pollIntervalMs);
    return () => window.clearInterval(timer);
  }, [token, status?.status, load, pollIntervalMs]);

  async function run(operation: TelegramOperation, action: () => Promise<void>) {
    if (busy) return;
    setBusy(operation);
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (reason) {
      fail(operation, reason);
    } finally {
      if (mounted.current) setBusy(null);
    }
  }

  const createToken = () => run("token", async () => {
    setCopied(false);
    setMockReply(null);
    setToken(await telegramApi.createLinkToken());
  });

  const confirm = () => run("confirm", async () => {
    const next = await telegramApi.confirmLink();
    setStatus(next);
    setToken(null);
    setNotice("Telegram подключен. Уведомления будут приходить согласно настройкам.");
  });

  const reject = () => run("reject", async () => {
    setStatus(await telegramApi.rejectLink());
    setNotice("Запрос отклонен. Этот Telegram-аккаунт не получит уведомления.");
  });

  const unlink = () => run("unlink", async () => {
    await telegramApi.unlink();
    setConfirmUnlink(false);
    setMockMessages([]);
    setNotice("Telegram отключен. Неотправленные уведомления отменены.");
    await load();
  });

  const sendTest = () => run("test", async () => {
    const result = await notificationsApi.sendTest();
    setNotice(`Тестовое уведомление: ${deliveryStatus(result.status).label.toLowerCase()}.`);
    if (status) await refreshMock(status);
  });

  const simulateStart = () => run("mock", async () => {
    if (!token) return;
    const reply = await telegramApi.mockStart(token.token);
    setMockReply(reply.reply);
    await load();
  });

  async function copyCommand() {
    if (!token || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(token.command);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  const state = status?.status;
  const tone = state === "ACTIVE" ? "ok" : state === "PENDING" ? "warning" : "neutral";
  const label =
    status?.transport === "disabled"
      ? "Не настроено"
      : state === "ACTIVE"
        ? "Подключено"
        : state === "PENDING"
          ? "Ожидает подтверждения"
          : "Не подключено";
  const account = status?.telegram_username
    ? `@${status.telegram_username} (${status.telegram_user_hint ?? ""})`
    : status?.telegram_user_hint ?? "";

  return (
    <article className="integration-card telegram-card" aria-labelledby="telegram-heading" aria-busy={busy !== null || undefined}>
      <header className="integration-card-header">
        <div>
          <h2 id="telegram-heading">Telegram</h2>
          <p className="muted">
            Уведомления о важных письмах, дайджесты и команды бота. Полный текст писем в Telegram не отправляется.
          </p>
        </div>
        {status ? <span className={`status-pill status-${tone}`} data-testid="telegram-status">{label}</span> : null}
      </header>

      {loading ? <p className="muted" role="status">Загружаем состояние Telegram…</p> : null}
      {error && status ? <OperationError error={error} /> : null}
      {notice ? <div className="notice notice-success" role="status">{notice}</div> : null}

      {!loading && !status && error ? (
        // A secondary card: its load failure is shown inline, not as a page-level alert.
        <div className="notice notice-error" data-testid="telegram-load-error">
          <strong>{error.title}</strong>
          <p>{error.message}</p>
          {error.requestId ? <p className="request-id">Код запроса: <code>{error.requestId}</code></p> : null}
          <div className="integration-actions">
            <button className="button button-secondary button-small" type="button"
              onClick={() => { setError(null); setLoading(true); void load(); }}>
              Повторить
            </button>
          </div>
        </div>
      ) : null}

      {status?.transport === "disabled" ? (
        <div className="notice">
          <p>Telegram-бот не настроен на сервере. Подключение станет доступно после настройки администратором.</p>
        </div>
      ) : null}

      {status && status.transport !== "disabled" && state === "NOT_LINKED" ? (
        <div className="telegram-section">
          <ol className="telegram-steps">
            <li>Нажмите «Подключить Telegram» — появится одноразовая ссылка на 10 минут.</li>
            <li>Откройте ссылку в Telegram и нажмите «Старт» (или отправьте боту команду).</li>
            <li>Вернитесь сюда и подтвердите, что это ваш Telegram-аккаунт.</li>
          </ol>
          {!token ? (
            <div className="integration-actions">
              <button className="button button-primary" type="button" onClick={() => void createToken()} disabled={busy !== null}>
                {busy === "token" ? "Создаем ссылку…" : "Подключить Telegram"}
              </button>
            </div>
          ) : (
            <div className="telegram-token" aria-live="polite">
              {token.deep_link ? (
                <a className="button button-primary telegram-open" href={token.deep_link} target="_blank" rel="noopener noreferrer">
                  Открыть бота в Telegram
                </a>
              ) : null}
              <p className="field-hint">Или отправьте боту команду:</p>
              <div className="telegram-command">
                <code data-testid="telegram-command">{token.command}</code>
                {typeof navigator !== "undefined" && navigator.clipboard ? (
                  <button className="button button-secondary button-small" type="button" onClick={() => void copyCommand()}>
                    {copied ? "Скопировано" : "Скопировать"}
                  </button>
                ) : null}
              </div>
              <p className="muted small">
                Ссылка одноразовая и действует до {formatDateTime(token.expires_at)}. Никому ее не передавайте.
                Ожидаем сообщение от Telegram…
              </p>
              {status.transport === "mock" ? (
                <div className="notice notice-warning telegram-demo">
                  <strong>Демо-режим: реальный Telegram не используется</strong>
                  <p>Имитируйте отправку команды /start от тестового пользователя Telegram.</p>
                  <button className="button button-secondary button-small" type="button" onClick={() => void simulateStart()} disabled={busy !== null}>
                    Имитировать /start в Telegram
                  </button>
                  {mockReply ? <p className="small">Ответ бота: {mockReply}</p> : null}
                </div>
              ) : null}
              <div className="integration-actions">
                <button className="button button-secondary" type="button" onClick={() => void createToken()} disabled={busy !== null}>
                  Создать новую ссылку
                </button>
              </div>
            </div>
          )}
        </div>
      ) : null}

      {status && state === "PENDING" ? (
        <div className="confirm-panel" role="group" aria-labelledby="telegram-confirm-heading">
          <h3 id="telegram-confirm-heading">Подтвердите подключение Telegram</h3>
          <p>
            Запрос от аккаунта <strong>{account}</strong>
            {status.pending_expires_at ? <> · действует до {formatDateTime(status.pending_expires_at)}</> : null}.
          </p>
          <p className="muted small">Подтверждайте, только если вы сами только что открыли ссылку в своем Telegram.</p>
          <div className="form-actions">
            <button className="button button-primary" type="button" onClick={() => void confirm()} disabled={busy !== null}>
              {busy === "confirm" ? "Подтверждаем…" : "Подтвердить"}
            </button>
            <button className="button button-secondary" type="button" onClick={() => void reject()} disabled={busy !== null}>
              Отклонить
            </button>
          </div>
        </div>
      ) : null}

      {status && state === "ACTIVE" ? (
        <div className="telegram-section">
          <dl className="integration-facts">
            <div>
              <dt>Аккаунт</dt>
              <dd>{account || "—"}</dd>
            </div>
            <div>
              <dt>Подключено</dt>
              <dd>{status.linked_at ? formatDateTime(status.linked_at) : "—"}</dd>
            </div>
          </dl>
          <div className="integration-actions">
            <button className="button button-primary" type="button" onClick={() => void sendTest()} disabled={busy !== null}>
              {busy === "test" ? "Отправляем…" : "Отправить тестовое уведомление"}
            </button>
            <Link className="button button-secondary" to="/notifications">Настройки уведомлений</Link>
            {!confirmUnlink ? (
              <button className="button button-danger-outline" type="button" onClick={() => setConfirmUnlink(true)} disabled={busy !== null}>
                Отключить
              </button>
            ) : null}
          </div>
          {confirmUnlink ? (
            <div className="confirm-panel" role="group" aria-labelledby="telegram-unlink-heading">
              <h3 id="telegram-unlink-heading">Отключить Telegram?</h3>
              <p>Уведомления перестанут приходить, неотправленные будут отменены. Подключить снова можно в любой момент.</p>
              <div className="form-actions">
                <button className="button button-danger" type="button" onClick={() => void unlink()} disabled={busy !== null}>
                  {busy === "unlink" ? "Отключаем…" : "Да, отключить"}
                </button>
                <button className="button button-secondary" type="button" onClick={() => setConfirmUnlink(false)} disabled={busy !== null}>
                  Отмена
                </button>
              </div>
            </div>
          ) : null}
          {status.transport === "mock" && mockMessages.length > 0 ? (
            <section className="telegram-demo" aria-labelledby="telegram-mock-heading">
              <h3 id="telegram-mock-heading">Демо: сообщения mock-бота</h3>
              <ul className="telegram-mock-list">
                {mockMessages.map((item) => (
                  <li key={item.message_id}>
                    <span className="muted small">{formatDateTime(item.sent_at)}</span>
                    <p>{stripHtml(item.text)}</p>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
