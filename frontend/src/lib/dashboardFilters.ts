import { providerLabel } from "./integrations";
import { isPriorityBand, priorityBand } from "./priority";
import type { PriorityBand } from "./priority";
import type { AttentionItem, SourceDetail } from "../types";

/** Source type used for items whose source detail could not be loaded. */
export const UNKNOWN_SOURCE = "__unknown__";

export interface DashboardFilters {
  query: string;
  bands: PriorityBand[];
  /** Source types (`SourceDetail.source_type`), or UNKNOWN_SOURCE. Empty = all. */
  sources: string[];
}

export const EMPTY_FILTERS: DashboardFilters = { query: "", bands: [], sources: [] };

export function readFilters(params: URLSearchParams): DashboardFilters {
  return {
    query: params.get("q") ?? "",
    bands: params.getAll("priority").filter(isPriorityBand),
    sources: params.getAll("source").filter((value) => value.trim() !== ""),
  };
}

export function writeFilters(filters: DashboardFilters): URLSearchParams {
  const params = new URLSearchParams();
  if (filters.query.trim()) params.set("q", filters.query);
  filters.bands.forEach((band) => params.append("priority", band));
  filters.sources.forEach((source) => params.append("source", source));
  return params;
}

export function hasActiveFilters(filters: DashboardFilters): boolean {
  return filters.query.trim() !== "" || filters.bands.length > 0 || filters.sources.length > 0;
}

export function normalizeText(value: string): string {
  return value.toLocaleLowerCase("ru-RU").replaceAll("ё", "е").replace(/\s+/g, " ").trim();
}

/** Text that search runs over: AI fields always, source title/content once loaded. */
export function searchableText(item: AttentionItem, source?: SourceDetail): string {
  return normalizeText(
    [item.summary, item.importance_reason, item.next_step, source?.title, source?.content].filter(Boolean).join(" "),
  );
}

export type SourceLookup = (sourceId: string) => SourceDetail | undefined;

export function sourceTypeOf(item: AttentionItem, lookup: SourceLookup): string | undefined {
  return lookup(item.source_id)?.source_type;
}

export function filterItems(
  items: AttentionItem[],
  filters: DashboardFilters,
  lookup: SourceLookup,
  isSourceFailed: (sourceId: string) => boolean = () => false,
): AttentionItem[] {
  const terms = normalizeText(filters.query).split(" ").filter(Boolean);
  return items.filter((item) => {
    if (filters.bands.length > 0 && !filters.bands.includes(priorityBand(item.score))) return false;
    if (filters.sources.length > 0) {
      const type = sourceTypeOf(item, lookup) ?? (isSourceFailed(item.source_id) ? UNKNOWN_SOURCE : undefined);
      if (type === undefined || !filters.sources.includes(type)) return false;
    }
    if (terms.length > 0) {
      const text = searchableText(item, lookup(item.source_id));
      if (!terms.every((term) => text.includes(term))) return false;
    }
    return true;
  });
}

export function groupByBand(items: AttentionItem[]): Map<PriorityBand, AttentionItem[]> {
  const groups = new Map<PriorityBand, AttentionItem[]>();
  for (const item of items) {
    const band = priorityBand(item.score);
    groups.set(band, [...(groups.get(band) ?? []), item]);
  }
  return groups;
}

export function sourceOptionLabel(value: string): string {
  return value === UNKNOWN_SOURCE ? "Источник недоступен" : providerLabel(value);
}
