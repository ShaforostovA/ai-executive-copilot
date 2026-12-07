import { useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { useAuth } from "../auth/AuthContext";
import { DashboardToolbar } from "../components/DashboardToolbar";
import type { SourceOption } from "../components/DashboardToolbar";
import { IntegrationList } from "../components/IntegrationList";
import { DashboardSkeleton, EmptyState, ErrorState } from "../components/States";
import { OriginBadge } from "../components/OriginBadge";
import { PriorityGroup } from "../components/PriorityGroup";
import { SyncStatusMessage } from "../components/SyncStatusMessage";
import { useYandexSync } from "../integrations/useYandexSync";
import {
  UNKNOWN_SOURCE,
  filterItems,
  groupByBand,
  hasActiveFilters,
  readFilters,
  writeFilters,
} from "../lib/dashboardFilters";
import type { DashboardFilters } from "../lib/dashboardFilters";
import { findYandexIntegration, formatDateTime } from "../lib/integrations";
import { PRIORITY_BANDS, priorityBand } from "../lib/priority";
import type { PriorityBand } from "../lib/priority";
import { useSourceStore } from "../sources/useSource";
import type { Digest } from "../types";

/** Upper bound of source details prefetched for source filtering and search. */
export const MAX_SOURCE_PREFETCH = 200;

interface LoadError {
  message: string;
  requestId?: string;
}

export function DashboardPage() {
  const auth = useAuth();
  const [digest, setDigest] = useState<Digest | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<LoadError | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = useMemo(() => readFilters(searchParams), [searchParams]);
  const deferredQuery = useDeferredValue(filters.query);
  const store = useSourceStore();

  const handleError = useCallback((reason: unknown) => {
    if (reason instanceof ApiError && reason.status === 401) {
      auth.expireSession();
      return;
    }
    setError({
      message: reason instanceof Error ? reason.message : "Неизвестная ошибка.",
      requestId: reason instanceof ApiError ? reason.requestId : undefined,
    });
  }, [auth]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDigest(await api.dashboard());
    } catch (reason) {
      handleError(reason);
    } finally {
      setLoading(false);
    }
  }, [handleError]);

  /** Re-reads the digest while keeping the current cards on screen. */
  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      setDigest(await api.dashboard());
      setError(null);
    } catch (reason) {
      handleError(reason);
    } finally {
      setRefreshing(false);
    }
  }, [handleError]);

  // Sync returns counters only; the new attention items come from a fresh Dashboard digest.
  const sync = useYandexSync(refresh);

  useEffect(() => {
    let active = true;
    api.dashboard()
      .then((result) => {
        if (active) setDigest(result);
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

  const items = useMemo(() => digest?.attention_items ?? [], [digest]);
  const prefetchIds = useMemo(
    () => [...new Set(items.slice(0, MAX_SOURCE_PREFETCH).map((item) => item.source_id))],
    [items],
  );

  useEffect(() => {
    store.ensure(prefetchIds);
  }, [store, prefetchIds]);

  const lookup = useCallback((sourceId: string) => {
    const entry = store.get(sourceId);
    return entry?.status === "ready" ? entry.source : undefined;
  }, [store]);
  const isFailed = useCallback((sourceId: string) => store.get(sourceId)?.status === "error", [store]);

  // Re-evaluated on every store update (useSourceStore subscribes this component).
  let sourcesPending = 0;
  const sourceCounts = new Map<string, number>();
  for (const id of prefetchIds) {
    const entry = store.get(id);
    if (!entry || entry.status === "loading") sourcesPending += 1;
  }
  for (const item of items) {
    const entry = store.get(item.source_id);
    const key = entry?.status === "ready" ? entry.source.source_type : entry?.status === "error" ? UNKNOWN_SOURCE : null;
    if (key) sourceCounts.set(key, (sourceCounts.get(key) ?? 0) + 1);
  }
  const sourceOptions: SourceOption[] = [...sourceCounts.entries()]
    .map(([value, count]) => ({ value, count }))
    .sort((a, b) => (a.value === UNKNOWN_SOURCE ? 1 : b.value === UNKNOWN_SOURCE ? -1 : a.value.localeCompare(b.value)));
  // Keep selected but not yet resolved sources visible so the filter can be removed.
  for (const value of filters.sources) {
    if (!sourceCounts.has(value)) sourceOptions.push({ value, count: 0 });
  }

  const bandCounts = useMemo(() => {
    const counts = { critical: 0, high: 0, medium: 0, low: 0 } as Record<PriorityBand, number>;
    items.forEach((item) => {
      counts[priorityBand(item.score)] += 1;
    });
    return counts;
  }, [items]);

  const effectiveFilters = { ...filters, query: deferredQuery };
  const filtered = filterItems(items, effectiveFilters, lookup, isFailed);
  const groups = groupByBand(filtered);
  const filtersActive = hasActiveFilters(filters);

  function changeFilters(next: DashboardFilters) {
    setSearchParams(writeFilters(next), { replace: true });
  }

  const yandex = digest ? findYandexIntegration(digest.integrations) : null;

  return (
    <div className="dashboard-grid">
      <section className="attention-section" aria-labelledby="attention-heading">
        <div className="section-heading dashboard-heading">
          <div>
            <p className="eyebrow">Обзор руководителя</p>
            <h1 id="attention-heading">Что требует внимания</h1>
            {digest && !loading ? (
              <p className="muted small">
                Обновлено {formatDateTime(digest.generated_at)}
                {refreshing ? " · обновляем…" : null}
              </p>
            ) : null}
          </div>
          <div className="heading-actions">
            {digest ? <OriginBadge origin={digest.data_origin} /> : null}
            {digest && !loading ? (
              <button
                className="button button-secondary button-small"
                type="button"
                onClick={() => void refresh()}
                disabled={refreshing}
              >
                {refreshing ? "Обновляем…" : "Обновить"}
              </button>
            ) : null}
          </div>
        </div>

        {loading ? <DashboardSkeleton /> : null}
        {!loading && error ? (
          <ErrorState message={error.message} requestId={error.requestId} onRetry={() => void load()} />
        ) : null}

        {!loading && !error && digest && items.length === 0 ? (
          <EmptyState>
            {yandex ? (
              <p>
                Новые приоритетные события появятся здесь после анализа писем. Запустите синхронизацию
                Яндекс Почты на панели интеграций.
              </p>
            ) : (
              <>
                <p>Источники пока не подключены, поэтому анализировать нечего.</p>
                <Link className="button button-primary button-inline" to="/integrations">Подключить Яндекс Почту</Link>
              </>
            )}
          </EmptyState>
        ) : null}

        {!loading && !error && digest && items.length > 0 ? (
          <>
            <div className="priority-summary" aria-label="Сводка по важности">
              {PRIORITY_BANDS.map((band) => (
                <div className={`summary-tile summary-${band.id}`} key={band.id}>
                  <span className="summary-count">{bandCounts[band.id]}</span>
                  <span className="summary-label">{band.label}</span>
                </div>
              ))}
            </div>
            <DashboardToolbar
              filters={filters}
              bandCounts={bandCounts}
              sourceOptions={sourceOptions}
              sourcesPending={sourcesPending}
              sourcesTotal={prefetchIds.length}
              onChange={changeFilters}
            />
            {items.length > MAX_SOURCE_PREFETCH ? (
              <p className="notice small">
                Фильтр по источнику и поиск по тексту писем учитывают первые {MAX_SOURCE_PREFETCH} событий.
                Поиск по AI-резюме, причине и действию работает для всех {items.length}.
              </p>
            ) : null}
            <p className="results-count" role="status" aria-live="polite">
              {filtersActive ? `Найдено событий: ${filtered.length} из ${items.length}` : `Всего событий: ${items.length}`}
            </p>
            {filtered.length === 0 ? (
              <EmptyState title="Ничего не найдено">
                <p>Измените запрос или условия фильтрации.</p>
                <button
                  className="button button-secondary button-inline"
                  type="button"
                  onClick={() => changeFilters({ query: "", bands: [], sources: [] })}
                >
                  Сбросить фильтры
                </button>
              </EmptyState>
            ) : (
              <div className="priority-groups">
                {PRIORITY_BANDS.filter((band) => groups.has(band.id)).map((band) => (
                  <PriorityGroup band={band} items={groups.get(band.id)!} lookup={lookup} key={band.id} />
                ))}
              </div>
            )}
          </>
        ) : null}
      </section>
      {digest && !loading && !error ? (
        <IntegrationList
          integrations={digest.integrations}
          yandexControls={yandex ? (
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
      ) : null}
    </div>
  );
}
