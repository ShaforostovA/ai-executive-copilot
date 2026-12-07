import { useId } from "react";
import { hasActiveFilters, sourceOptionLabel } from "../lib/dashboardFilters";
import type { DashboardFilters } from "../lib/dashboardFilters";
import { PRIORITY_BANDS } from "../lib/priority";
import type { PriorityBand } from "../lib/priority";

export interface SourceOption {
  value: string;
  count: number;
}

interface DashboardToolbarProps {
  filters: DashboardFilters;
  bandCounts: Record<PriorityBand, number>;
  sourceOptions: SourceOption[];
  sourcesPending: number;
  sourcesTotal: number;
  onChange: (filters: DashboardFilters) => void;
}

function toggle<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}

export function DashboardToolbar({
  filters,
  bandCounts,
  sourceOptions,
  sourcesPending,
  sourcesTotal,
  onChange,
}: DashboardToolbarProps) {
  const ids = useId();
  return (
    <div className="dashboard-toolbar" role="search" aria-label="Поиск и фильтры событий">
      <div className="toolbar-search">
        <label htmlFor={`${ids}-search`}>Поиск по событиям</label>
        <input
          id={`${ids}-search`}
          type="search"
          value={filters.query}
          placeholder="Резюме, причина, действие или текст письма"
          onChange={(event) => onChange({ ...filters, query: event.target.value })}
          autoComplete="off"
          spellCheck={false}
        />
      </div>

      <fieldset className="filter-group">
        <legend>Важность</legend>
        <div className="chip-row">
          {PRIORITY_BANDS.map((band) => (
            <button
              key={band.id}
              type="button"
              className={`chip chip-${band.id}`}
              aria-pressed={filters.bands.includes(band.id)}
              onClick={() => onChange({ ...filters, bands: toggle(filters.bands, band.id) })}
              title={band.description}
            >
              {band.label}
              <span className="chip-count">{bandCounts[band.id]}</span>
            </button>
          ))}
        </div>
      </fieldset>

      <fieldset className="filter-group">
        <legend>Источник</legend>
        {sourceOptions.length > 0 ? (
          <div className="chip-row">
            {sourceOptions.map((option) => (
              <button
                key={option.value}
                type="button"
                className="chip"
                aria-pressed={filters.sources.includes(option.value)}
                onClick={() => onChange({ ...filters, sources: toggle(filters.sources, option.value) })}
              >
                {sourceOptionLabel(option.value)}
                <span className="chip-count">{option.count}</span>
              </button>
            ))}
          </div>
        ) : null}
        {sourcesPending > 0 ? (
          <p className="filter-hint" role="status">
            Определяем источники событий: {sourcesTotal - sourcesPending} из {sourcesTotal}
          </p>
        ) : null}
      </fieldset>

      {hasActiveFilters(filters) ? (
        <button
          className="button button-secondary button-small"
          type="button"
          onClick={() => onChange({ query: "", bands: [], sources: [] })}
        >
          Сбросить фильтры
        </button>
      ) : null}
    </div>
  );
}
