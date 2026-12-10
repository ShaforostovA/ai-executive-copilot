import { describe, expect, it } from "vitest";
import {
  emptyAttentionFilters,
  filterAttentionItems,
  priorityForScore,
  sourceTypeLabel,
} from "./attention";
import type { AttentionItem } from "../types";

const baseItem: AttentionItem = {
  item_id: "item-1",
  tenant_id: "tenant-1",
  owner_id: "owner-1",
  source_id: "source-1",
  source_type: "yandex_email",
  source_title: "Budget approval",
  score: 88,
  summary: "Review the invoice",
  importance_reason: "Deadline today",
  next_step: "Approve the budget",
  source_timestamp: "2026-12-09T09:00:00Z",
  data_origin: "LIVE",
};

describe("attention filters", () => {
  it("maps score thresholds to priority groups", () => {
    expect(priorityForScore(100)).toBe("critical");
    expect(priorityForScore(85)).toBe("critical");
    expect(priorityForScore(70)).toBe("high");
    expect(priorityForScore(40)).toBe("medium");
    expect(priorityForScore(39)).toBe("low");
  });

  it("filters by priority and source without additional source requests", () => {
    const items = [
      baseItem,
      { ...baseItem, item_id: "item-2", source_type: "calendar", score: 50 },
    ];
    expect(filterAttentionItems(items, { ...emptyAttentionFilters, priority: "critical" }))
      .toEqual([baseItem]);
    expect(filterAttentionItems(items, { ...emptyAttentionFilters, sourceType: "calendar" }))
      .toEqual([items[1]]);
  });

  it("searches source title, summary, reason and next step", () => {
    expect(filterAttentionItems([baseItem], { ...emptyAttentionFilters, query: "budget" }))
      .toEqual([baseItem]);
    expect(filterAttentionItems([baseItem], { ...emptyAttentionFilters, query: "invoice" }))
      .toEqual([baseItem]);
    expect(filterAttentionItems([baseItem], { ...emptyAttentionFilters, query: "deadline" }))
      .toEqual([baseItem]);
    expect(filterAttentionItems([baseItem], { ...emptyAttentionFilters, query: "approve" }))
      .toEqual([baseItem]);
    expect(filterAttentionItems([baseItem], { ...emptyAttentionFilters, query: "missing" }))
      .toEqual([]);
  });

  it("provides readable source labels", () => {
    expect(sourceTypeLabel("yandex_email")).toBe("Яндекс Почта");
    expect(sourceTypeLabel("synthetic")).toBe("Синтетический источник");
    expect(sourceTypeLabel("custom")).toBe("custom");
  });
});


describe("calendar dashboard sources", () => {
  it("labels and filters calendar events together with mail", () => {
    const calendarItem = { ...baseItem, item_id: "calendar-1", source_type: "yandex_calendar" };
    expect(sourceTypeLabel("yandex_calendar")).toBe("Яндекс Календарь");
    expect(filterAttentionItems(
      [baseItem, calendarItem],
      { ...emptyAttentionFilters, sourceType: "yandex_calendar" },
    )).toEqual([calendarItem]);
  });
});
