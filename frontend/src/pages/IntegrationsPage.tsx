import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { api } from "../lib/api";
import {
  describeOperationError,
  findYandexIntegration,
  formatDateTime,
  integrationStatusLabel,
  providerLabel,
  statusTone,
} from "../lib/integrations";
import type { OperationErrorView } from "../lib/integrations";
import { useYandexSync } from "../integrations/useYandexSync";
import { ErrorState, LoadingState } from "../components/States";
import { OperationError } from "../components/OperationError";
import { OriginBadge } from "../components/OriginBadge";
import { SyncStatusMessage } from "../components/SyncStatusMessage";
import { YANDEX_FOLDER, YandexConnectForm } from "../components/YandexConnectForm";
import { YandexCalendarIntegration } from "../components/YandexCalendarIntegration";
import type { IntegrationStatus, YandexSchedulerStatus } from "../types";
import { YANDEX_CALENDAR_PROVIDER, YANDEX_PROVIDER } from "../types";
import { TelegramIntegrationCard } from "../telegram/TelegramIntegrationCard";

/** Legacy fallback for responses without credentials_configured; server state takes precedence. */
type LocalKnowledge = "connected" | "revoked" | "verified" | null;

export function IntegrationsPage() {
  const [params]=useSearchParams();
  const focus=params.get("setup");
  if(focus && ["yandex_email","yandex_calendar","telegram"].includes(focus))return <div className="integrations-page">
    <Link to="/settings?tab=wizard">← Вернуться к мастеру</Link>
    {focus==="telegram"?<TelegramIntegrationCard/>:<YandexSources only={focus}/>}
    <Link className="button" to="/settings?tab=wizard">Продолжить настройку</Link>
  </div>;
  return (
    <div className="integrations-page">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Источники данных</p>
          <h1 id="integrations-heading">Интеграции</h1>
        </div>
      </div>

      <YandexSources />
      <TelegramIntegrationCard />
      <ServicePanel />
    </div>
  );
}

export function YandexSources({only,onChanged}:{only?:string;onChanged?:()=>void}) {
  const { expireSession } = useAuth();
  const [integrations, setIntegrations] = useState<IntegrationStatus[] | null>(null);
  const [scheduler, setScheduler] = useState<YandexSchedulerStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<OperationErrorView | null>(null);
  const [knowledge, setKnowledge] = useState<LocalKnowledge>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [confirmRevoke, setConfirmRevoke] = useState(false);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState<OperationErrorView | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [verifyError, setVerifyError] = useState<OperationErrorView | null>(null);
  const [verifyNotice, setVerifyNotice] = useState<string | null>(null);
  const [dashboardNote, setDashboardNote] = useState<string | undefined>();
  const confirmRef = useRef<HTMLDivElement>(null);

  const handleLoadError = useCallback((reason: unknown) => {
    const view = describeOperationError("load", reason);
    if (view.sessionExpired) {
      expireSession();
      return;
    }
    setLoadError(view);
  }, [expireSession]);

  const reload = useCallback(async () => {
    setLoadError(null);
    try {
      setIntegrations(await api.integrations());
    } catch (reason) {
      handleLoadError(reason);
    } finally {
      setLoading(false);
    }
  }, [handleLoadError]);

  useEffect(() => {
    let active = true;
    api.yandexScheduler()
      .then((status) => {
        if (active) setScheduler(status);
      })
      .catch(() => undefined);
    api.integrations()
      .then((result) => {
        if (active) setIntegrations(result);
      })
      .catch((reason: unknown) => {
        if (active) handleLoadError(reason);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [handleLoadError]);

  const afterSync = useCallback(async () => {
    setKnowledge("verified");
    setDashboardNote(undefined);
    setVerifyNotice(null);
    // Sync returns counters only: re-read integrations and the Dashboard digest.
    const [integrationsResult, digestResult] = await Promise.allSettled([api.integrations(), api.dashboard()]);
    if (integrationsResult.status === "fulfilled") setIntegrations(integrationsResult.value);
    setDashboardNote(
      digestResult.status === "fulfilled"
        ? `Dashboard обновлен: приоритетных событий — ${digestResult.value.attention_items.length}.`
        : "Не удалось обновить Dashboard, откройте его вручную.",
    );
    onChanged?.();
  }, [onChanged]);
  const sync = useYandexSync(afterSync);

  useEffect(() => {
    if (confirmRevoke) confirmRef.current?.focus();
  }, [confirmRevoke]);

  function handleConnected(integration: IntegrationStatus) {
    setIntegrations((current) => [
      ...(current ?? []).filter((item) => item.provider !== YANDEX_PROVIDER),
      integration,
    ].sort((a, b) => a.provider.localeCompare(b.provider)));
    onChanged?.();
    setKnowledge("connected");
    setFormOpen(false);
    setConfirmRevoke(false);
    setRevokeError(null);
    setVerifyError(null);
    setVerifyNotice(null);
    setDashboardNote(undefined);
    sync.reset();
  }

  async function verify() {
    if (verifying) return;
    setVerifying(true);
    setVerifyError(null);
    setVerifyNotice(null);
    try {
      const response = await api.verifyYandex();
      const integration = response.integration;
      setIntegrations((current) => [
        ...(current ?? []).filter((item) => item.provider !== YANDEX_PROVIDER),
        integration,
      ].sort((a, b) => a.provider.localeCompare(b.provider)));
      setKnowledge("verified");
      setVerifyNotice("Подключение к Яндекс Почте подтверждено без AI-анализа.");
      await reload();
    } catch (reason) {
      const view = describeOperationError("verify", reason);
      if (view.sessionExpired) {
        expireSession();
        return;
      }
      setVerifyError(view);
    } finally {
      setVerifying(false);
      onChanged?.();
    }
  }

  async function revoke() {
    if (revoking) return;
    setRevoking(true);
    setRevokeError(null);
    try {
      await api.revokeYandex();
      onChanged?.();
      setKnowledge("revoked");
      setConfirmRevoke(false);
      setFormOpen(false);
      setDashboardNote(undefined);
      setVerifyError(null);
      setVerifyNotice(null);
      sync.reset();
      await reload();
    } catch (reason) {
      const view = describeOperationError("revoke", reason);
      if (view.sessionExpired) {
        expireSession();
        return;
      }
      setRevokeError(view);
    } finally {
      setRevoking(false);
    }
  }

  if (loading) return <LoadingState label="Загружаем интеграции…" />;
  if (loadError && integrations === null) {
    return (
      <section className="integrations-page">
        <OperationError error={loadError} />
        <button className="button button-secondary" type="button" onClick={() => { setLoading(true); void reload(); }}>
          Повторить загрузку подключений Яндекса
        </button>
      </section>
    );
  }

  const list = integrations ?? [];
  const yandex = findYandexIntegration(list);
  const calendarIntegration = list.find((item) => item.provider === YANDEX_CALENDAR_PROVIDER);
  const others = list.filter((item) => ![YANDEX_PROVIDER, YANDEX_CALENDAR_PROVIDER].includes(item.provider));
  const hasCredentials = yandex !== null &&
    (yandex.credentials_configured ?? knowledge !== "revoked");
  const revoked = knowledge === "revoked" || (yandex?.credentials_configured === false);
  const canOperate = hasCredentials && !revoked;
  const busy = sync.running || revoking || verifying;

  let label = "Не подключено";
  let tone: ReturnType<typeof statusTone> = "neutral";
  if (yandex && revoked) {
    label = "Отключено";
  } else if (yandex && yandex.status === "NOT_CONFIGURED" && (
    yandex.credentials_configured === true ||
    (yandex.credentials_configured === undefined && knowledge === "connected")
  )) {
    label = "Ожидает проверки";
    tone = "warning";
  } else if (yandex) {
    label = integrationStatusLabel(yandex);
    tone = yandex.status === "NOT_CONFIGURED" ? "warning" : statusTone(yandex.status);
  }

  const showForm = !canOperate || formOpen;

  return (
    <>
      {loadError ? <OperationError error={loadError} /> : null}

      {only!=="yandex_calendar"&&<article className="integration-card" aria-labelledby="yandex-heading" aria-busy={busy || undefined}>
        <header className="integration-card-header">
          <div>
            <h2 id="yandex-heading">Яндекс Почта</h2>
            <p className="muted">
              Письма из выбранных папок импортируются по IMAP только на чтение без обязательного AI-анализа. Анализ выполняется только при его отдельном включении.
            </p>
          </div>
          <span className={`status-pill status-${tone}`} data-testid="yandex-status">{label}</span>
        </header>

        {yandex ? (
          <dl className="integration-facts">
            <div>
              <dt>Последняя синхронизация</dt>
              <dd>{yandex.last_sync_at ? formatDateTime(yandex.last_sync_at) : "еще не выполнялась"}</dd>
            </div>
            <div>
              <dt>Папка</dt>
              <dd>{yandex.folders?.join(", ") || YANDEX_FOLDER}</dd>
            </div>
            <div>
              <dt>Комментарий сервера</dt>
              <dd>{yandex.detail}</dd>
            </div>
            <div>
              <dt>Данные</dt>
              <dd><OriginBadge origin={yandex.data_origin} /></dd>
            </div>
          </dl>
        ) : null}
        <dl className="integration-facts">
          <div>
            <dt>Фоновая синхронизация</dt>
            <dd>{scheduler?.active ? `Включена, каждые ${scheduler.interval_seconds} сек.` : "Выключена"}</dd>
          </div>
        </dl>

        {yandex && !revoked && hasCredentials && yandex.status === "NOT_CONFIGURED" ? (
          <div className="notice notice-warning" role="status">
            <strong>Учетные данные сохранены, вход еще не проверен</strong>
            <p>
              Сервер хранит пароль приложения в зашифрованном виде. Нажмите «Проверить подключение» —
              проверка IMAP выполняется без чтения писем и AI-анализа.
            </p>
          </div>
        ) : null}
        {revoked ? (
          <div className="notice" role="status">
            <strong>Яндекс Почта отключена</strong>
            <p>Пароль приложения удален с сервера. Импортированные письма и результаты анализа сохранены.</p>
          </div>
        ) : null}

        {canOperate ? (
          <div className="integration-actions">
            <button className="button button-secondary" type="button" onClick={() => void verify()} disabled={busy}>
              {verifying ? "Проверка…" : "Проверить подключение"}
            </button>
            <button className="button button-primary" type="button" onClick={() => void sync.run()} disabled={busy}>
              {sync.running ? "Синхронизация…" : "Синхронизировать сейчас"}
            </button>
            {!formOpen ? (
              <button
                className="button button-secondary"
                type="button"
                onClick={() => { setFormOpen(true); setConfirmRevoke(false); }}
                disabled={busy}
              >
                Обновить пароль приложения
              </button>
            ) : null}
            {!confirmRevoke ? (
              <button
                className="button button-danger-outline"
                type="button"
                onClick={() => { setConfirmRevoke(true); setFormOpen(false); setRevokeError(null); }}
                disabled={busy}
              >
                Отключить
              </button>
            ) : null}
          </div>
        ) : null}

        {verifyError ? <OperationError error={verifyError} /> : null}
        {verifyNotice ? <div className="notice notice-success" role="status">{verifyNotice}</div> : null}
        <SyncStatusMessage state={sync.state} dashboardNote={dashboardNote} />
        {sync.state.phase === "success" ? (
          <p className="small"><Link to="/">Перейти к приоритетам</Link></p>
        ) : null}

        {confirmRevoke ? (
          <div
            className="confirm-panel"
            role="group"
            aria-labelledby="revoke-heading"
            aria-describedby="revoke-description"
            ref={confirmRef}
            tabIndex={-1}
          >
            <h3 id="revoke-heading">Отключить Яндекс Почту?</h3>
            <p id="revoke-description">
              Сервер удалит сохраненный пароль приложения и сбросит позицию синхронизации. Уже импортированные
              письма и результаты анализа останутся на Dashboard.
            </p>
            {revokeError ? <OperationError error={revokeError} /> : null}
            <div className="form-actions">
              <button className="button button-danger" type="button" onClick={() => void revoke()} disabled={revoking}>
                {revoking ? "Отключаем…" : "Да, отключить"}
              </button>
              <button
                className="button button-secondary"
                type="button"
                onClick={() => { setConfirmRevoke(false); setRevokeError(null); }}
                disabled={revoking}
              >
                Отмена
              </button>
            </div>
          </div>
        ) : null}

        {showForm ? (
          <YandexConnectForm
            mode={canOperate ? "replace" : "connect"}
            disabled={busy}
            onConnected={handleConnected}
            onCancel={canOperate ? () => setFormOpen(false) : undefined}
          />
        ) : null}
      </article>}

      {only!=="yandex_email"&&<YandexCalendarIntegration integration={calendarIntegration} onChanged={onChanged} />}

      {!only&&others.length > 0 ? (
        <section className="integrations-panel" aria-labelledby="other-integrations-heading">
          <h2 id="other-integrations-heading">Другие источники</h2>
          <ul className="integration-list">
            {others.map((integration) => (
              <li key={integration.integration_id}>
                <div>
                  <strong>{providerLabel(integration.provider)}</strong>
                  <p>{integration.detail}</p>
                </div>
                <div className="integration-status">
                  <OriginBadge origin={integration.data_origin} />
                  <span>{integrationStatusLabel(integration)}</span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}

function ServicePanel() {
  const [services, setServices] = useState<Awaited<ReturnType<typeof api.services>>>();
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    api.services().then((rows) => { if (active) setServices(rows); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [attempt]);
  return <section className="integrations-panel" aria-label="Системные сервисы">
    <h2>Системные сервисы</h2>
    <p>Параметры меняет администратор. Настройка не подтверждает доступность сервиса.</p>
    {failed ? <ErrorState message="Состояние сервисов недоступно" onRetry={() => {
      setFailed(false); setAttempt((n) => n + 1);
    }} /> : services ? <ul className="integration-list">
      {services.map((row) => <li key={row.name}><div><strong>{row.name}</strong>
        <p>{row.mode === "disabled" ? "Отключено" : row.mode === "mock" ? "MOCK" : "Настроено"}
          {" · "}{row.last_success ? "Последний успех " + new Date(row.last_success).toLocaleString("ru") : "Нет подтверждения работы"}</p>
        {row.problem && <p className="field-error">{row.problem}</p>}
        <small>Настройка · {row.setup}</small></div></li>)}
    </ul> : <LoadingState />}
  </section>;
}
