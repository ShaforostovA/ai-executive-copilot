import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { meetingsApi } from "../meetings/api";
import type { DashboardActionItem } from "../meetings/types";
import { useAuth } from "../auth/AuthContext";
import { AttentionCard } from "../components/AttentionCard";
import { IntegrationList } from "../components/IntegrationList";
import { EmptyState, ErrorState, LoadingState } from "../components/States";
import { OriginBadge } from "../components/OriginBadge";
import { SyncStatusMessage } from "../components/SyncStatusMessage";
import { useYandexSync } from "../integrations/useYandexSync";
import { findYandexIntegration } from "../lib/integrations";
import {
  emptyAttentionFilters,
  filterAttentionItems,
  priorityForScore,
  priorityLabels,
  priorityOrder,
  sourceTypeLabel,
} from "../lib/attention";
import type { AttentionFilters } from "../lib/attention";
import type { Digest } from "../types";

const deadlineDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium" });

export function DashboardPage() {
  const auth = useAuth();
  const [digest, setDigest] = useState<Digest | null>(null);
  const [actionItems, setActionItems] = useState<DashboardActionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<AttentionFilters>(emptyAttentionFilters);

  const handleError = useCallback((reason: unknown) => {
    if (reason instanceof ApiError && reason.status === 401) {
      auth.expireSession();
      return;
    }
    setError(reason instanceof Error ? reason.message : "Неизвестная ошибка.");
  }, [auth]);

  const applyDashboard = useCallback(async () => {
    const [nextDigest, nextActionItems] = await Promise.all([
      api.dashboard(),
      meetingsApi.actionItems(),
    ]);
    setDigest(nextDigest);
    setActionItems(nextActionItems);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      await applyDashboard();
    } catch (reason) {
      handleError(reason);
    } finally {
      setLoading(false);
    }
  }, [applyDashboard, handleError]);

  // Sync returns counters only; the new attention items come from a fresh Dashboard digest.
  const refreshAfterSync = useCallback(async () => {
    try {
      await applyDashboard();
    } catch (reason) {
      handleError(reason);
    }
  }, [applyDashboard, handleError]);
  const sync = useYandexSync(refreshAfterSync);

  useEffect(() => {
    let active = true;
    Promise.all([api.dashboard(), meetingsApi.actionItems()])
      .then(([result, items]) => {
        if (active) {
          setDigest(result);
          setActionItems(items);
        }
      })
      .catch((reason: unknown) => {
        if (active) handleError(reason);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [handleError]);

  const sourceTypes = useMemo(() => Array.from(new Set(
    (digest?.attention_items ?? []).map((item) => item.source_type ?? "unknown"),
  )).sort(), [digest]);
  const filteredItems = useMemo(
    () => filterAttentionItems(digest?.attention_items ?? [], filters),
    [digest, filters],
  );
  const filtersActive = filters.query.trim() !== "" || filters.priority !== "all" || filters.sourceType !== "all";

  return (
    <div className="dashboard-grid">
      <section className="attention-section" aria-labelledby="attention-heading">
        <div className="section-heading">
          <div>
            <p className="eyebrow">Обзор руководителя</p>
            <h1 id="attention-heading">Что требует внимания</h1>
          </div>
          {digest ? <OriginBadge origin={digest.data_origin} /> : null}
        </div>
        {digest && digest.attention_items.length > 0 ? (
          <div className="attention-filters" aria-label="Фильтры событий">
            <label>
              Поиск по событиям
              <input
                type="search"
                value={filters.query}
                placeholder="Тема, резюме, причина или действие"
                onChange={(event) => setFilters((current) => ({ ...current, query: event.target.value }))}
              />
            </label>
            <label>
              Приоритет
              <select
                value={filters.priority}
                onChange={(event) => setFilters((current) => ({
                  ...current,
                  priority: event.target.value as AttentionFilters["priority"],
                }))}
              >
                <option value="all">Все приоритеты</option>
                {priorityOrder.map((priority) => (
                  <option value={priority} key={priority}>{priorityLabels[priority]}</option>
                ))}
              </select>
            </label>
            <label>
              Источник
              <select
                value={filters.sourceType}
                onChange={(event) => setFilters((current) => ({ ...current, sourceType: event.target.value }))}
              >
                <option value="all">Все источники</option>
                {sourceTypes.map((sourceType) => (
                  <option value={sourceType} key={sourceType}>{sourceTypeLabel(sourceType)}</option>
                ))}
              </select>
            </label>
            {filtersActive ? (
              <button
                className="button button-secondary button-small"
                type="button"
                onClick={() => setFilters(emptyAttentionFilters)}
              >
                Сбросить фильтры
              </button>
            ) : null}
            <span className="muted small" aria-live="polite">
              Показано {filteredItems.length} из {digest.attention_items.length}
            </span>
          </div>
        ) : null}
        {loading ? <LoadingState label="Загружаем приоритеты…" /> : null}
        {!loading && error ? <ErrorState message={error} onRetry={() => void load()} /> : null}
        {!loading && !error && digest?.attention_items.length === 0 ? <EmptyState /> : null}
        {!loading && !error && digest && digest.attention_items.length > 0 && filteredItems.length === 0 ? (
          <div className="state-panel">
            <h2>Нет событий по выбранным фильтрам</h2>
            <p>Измените запрос или сбросьте фильтры, чтобы снова увидеть события.</p>
            <button className="button button-secondary" type="button" onClick={() => setFilters(emptyAttentionFilters)}>
              Сбросить фильтры
            </button>
          </div>
        ) : null}
        {!loading && !error && digest ? (
          priorityOrder.map((priority) => {
            const items = filteredItems.filter((item) => priorityForScore(item.score) === priority);
            if (items.length === 0) return null;
            return (
              <section className="priority-group" key={priority} aria-labelledby={`priority-${priority}`}>
                <h2 id={`priority-${priority}`}>{priorityLabels[priority]} · {items.length}</h2>
                <div className="card-grid">
                  {items.map((item) => <AttentionCard item={item} key={item.item_id} />)}
                </div>
              </section>
            );
          })
        ) : null}
      </section>
      {digest && !loading && !error ? (
        <aside className="dashboard-sidebar">
          <section className="integrations-panel dashboard-actions" aria-labelledby="dashboard-actions-heading">
            <div className="section-heading">
              <h2 id="dashboard-actions-heading">Поручения из встреч</h2>
              <Link to="/meetings">Все встречи</Link>
            </div>
            {actionItems.length === 0 ? (
              <p className="muted">Предложенных и подтвержденных поручений нет.</p>
            ) : (
              <ul className="dashboard-action-list">
                {actionItems.map((item) => (
                  <li key={item.item_id}>
                    <div>
                      <Link to={`/meetings/${item.recording_id}`}>{item.text}</Link>
                      <p className="muted small">{item.recording_title}</p>
                    </div>
                    <div className="dashboard-action-meta">
                      {item.assignee ? <span>{item.assignee}</span> : <span>Ответственный не указан</span>}
                      {item.due_date || item.due_text ? (
                        <time dateTime={item.due_date ?? undefined}>
                          {item.due_date ? deadlineDate.format(new Date(`${item.due_date}T00:00:00Z`)) : item.due_text}
                        </time>
                      ) : <span>Срок не указан</span>}
                      <span className={`badge ${item.review_status === "confirmed" ? "badge-live" : "badge-demo"}`}>
                        {item.review_status === "confirmed" ? "Подтверждено" : "Требует подтверждения"}
                      </span>
                      {item.mock_transcript ? <span className="badge badge-demo">MOCK</span> : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <IntegrationList
            integrations={digest.integrations}
            yandexControls={findYandexIntegration(digest.integrations) ? (
              <>
                <button
                  className="button button-secondary button-small"
                  type="button"
                  onClick={() => void sync.run()}
                  disabled={sync.running}
                >
                  {sync.running ? "Синхронизация…" : "Синхронизировать"}
                </button>
                <SyncStatusMessage state={sync.state} />
              </>
            ) : undefined}
          />
        </aside>
      ) : null}
    </div>
  );
}
