import type { AttentionItem } from "../types";

export type PriorityGroup = "critical" | "high" | "medium" | "low";

export const priorityLabels: Record<PriorityGroup, string> = {
  critical: "Критический",
  high: "Высокий",
  medium: "Средний",
  low: "Низкий",
};

export const priorityOrder: PriorityGroup[] = ["critical", "high", "medium", "low"];

export function priorityForScore(score: number): PriorityGroup {
  if (score >= 85) return "critical";
  if (score >= 70) return "high";
  if (score >= 40) return "medium";
  return "low";
}

export interface AttentionFilters {
  query: string;
  priority: PriorityGroup | "all";
  sourceType: string;
}

export const emptyAttentionFilters: AttentionFilters = {
  query: "",
  priority: "all",
  sourceType: "all",
};

export function filterAttentionItems(
  items: AttentionItem[],
  filters: AttentionFilters,
): AttentionItem[] {
  const query = filters.query.trim().toLocaleLowerCase("ru-RU");
  return items.filter((item) => {
    if (filters.priority !== "all" && priorityForScore(item.score) !== filters.priority) return false;
    if (filters.sourceType !== "all" && (item.source_type ?? "unknown") !== filters.sourceType) {
      return false;
    }
    if (!query) return true;
    return [
      item.source_title,
      item.summary,
      item.importance_reason,
      item.next_step,
      item.source_type,
    ].some((value) => value?.toLocaleLowerCase("ru-RU").includes(query));
  });
}

export function sourceTypeLabel(sourceType: string): string {
  if (sourceType === "yandex_email") return "Яндекс Почта";
  if (sourceType === "telegram") return "Telegram";
  if (sourceType === "yandex_calendar") return "Яндекс Календарь";
  if (sourceType === "synthetic") return "Синтетический источник";
  if (sourceType === "email") return "Почта";
  return sourceType;
}
