import { describe, expect, it } from "vitest";
import {
  EMPTY_FILTERS,
  UNKNOWN_SOURCE,
  filterItems,
  groupByBand,
  hasActiveFilters,
  normalizeText,
  readFilters,
  sourceOptionLabel,
  writeFilters,
} from "./dashboardFilters";
import type { AttentionItem, SourceDetail } from "../types";

function item(id: string, score: number, overrides: Partial<AttentionItem> = {}): AttentionItem {
  return {
    item_id: `item-${id}`,
    tenant_id: "t",
    owner_id: "o",
    source_id: `source-${id}`,
    score,
    summary: `Summary ${id}`,
    importance_reason: `Reason ${id}`,
    next_step: `Step ${id}`,
    source_timestamp: "2026-12-07T10:00:00Z",
    data_origin: "LIVE",
    ...overrides,
  };
}

function source(id: string, type: string, title = `Title ${id}`, content = `Body ${id}`): SourceDetail {
  return {
    source_id: `source-${id}`,
    tenant_id: "t",
    owner_id: "o",
    external_id: id,
    source_type: type,
    title,
    content,
    source_timestamp: "2026-12-07T10:00:00Z",
    source_url: null,
    data_origin: "LIVE",
  };
}

const items = [
  item("a", 95, { summary: "Согласовать счёт поставщика" }),
  item("b", 70, { next_step: "Позвонить клиенту" }),
  item("c", 45),
  item("d", 10),
];
const sources = new Map([
  ["source-a", source("a", "yandex_email")],
  ["source-b", source("b", "yandex_email", "Продление контракта", "Клиент просит скидку")],
  ["source-c", source("c", "synthetic")],
]);
const lookup = (id: string) => sources.get(id);
const failed = (id: string) => id === "source-d";

describe("dashboard filters", () => {
  it("round-trips URL parameters and ignores unknown priorities", () => {
    const params = writeFilters({ query: "счет", bands: ["critical", "low"], sources: ["yandex_email"] });
    expect(params.toString()).toBe("q=%D1%81%D1%87%D0%B5%D1%82&priority=critical&priority=low&source=yandex_email");
    expect(readFilters(params)).toEqual({ query: "счет", bands: ["critical", "low"], sources: ["yandex_email"] });
    expect(readFilters(new URLSearchParams("priority=urgent&source="))).toEqual(EMPTY_FILTERS);
    expect(hasActiveFilters(EMPTY_FILTERS)).toBe(false);
    expect(hasActiveFilters({ ...EMPTY_FILTERS, query: "  " })).toBe(false);
  });

  it("normalizes case, ё and whitespace", () => {
    expect(normalizeText("  Счёт   ПОСТАВЩИКА ")).toBe("счет поставщика");
  });

  it("searches AI fields with all terms and ё-insensitivity", () => {
    expect(filterItems(items, { ...EMPTY_FILTERS, query: "счет" }, lookup).map((i) => i.item_id)).toEqual(["item-a"]);
    expect(filterItems(items, { ...EMPTY_FILTERS, query: "позвонить КЛИЕНТУ" }, lookup).map((i) => i.item_id)).toEqual(["item-b"]);
    expect(filterItems(items, { ...EMPTY_FILTERS, query: "счет клиенту" }, lookup)).toHaveLength(0);
  });

  it("searches loaded source title and content", () => {
    expect(filterItems(items, { ...EMPTY_FILTERS, query: "скидку" }, lookup).map((i) => i.item_id)).toEqual(["item-b"]);
    expect(filterItems(items, { ...EMPTY_FILTERS, query: "контракта" }, lookup).map((i) => i.item_id)).toEqual(["item-b"]);
  });

  it("filters by priority band", () => {
    expect(filterItems(items, { ...EMPTY_FILTERS, bands: ["high", "low"] }, lookup).map((i) => i.score)).toEqual([70, 10]);
  });

  it("filters by source type, including unavailable sources", () => {
    expect(filterItems(items, { ...EMPTY_FILTERS, sources: ["yandex_email"] }, lookup, failed)).toHaveLength(2);
    expect(filterItems(items, { ...EMPTY_FILTERS, sources: [UNKNOWN_SOURCE] }, lookup, failed).map((i) => i.item_id)).toEqual(["item-d"]);
    // Items whose source is still loading are not guessed into any source.
    expect(filterItems(items, { ...EMPTY_FILTERS, sources: [UNKNOWN_SOURCE] }, lookup)).toHaveLength(0);
  });

  it("combines filters", () => {
    expect(filterItems(items, { query: "body", bands: ["medium"], sources: ["synthetic"] }, lookup).map((i) => i.item_id)).toEqual(["item-c"]);
  });

  it("groups by band preserving order", () => {
    const groups = groupByBand([item("x", 90), item("y", 85), item("z", 20)]);
    expect(groups.get("critical")?.map((i) => i.item_id)).toEqual(["item-x", "item-y"]);
    expect(groups.get("low")).toHaveLength(1);
    expect(groups.has("high")).toBe(false);
  });

  it("labels source options", () => {
    expect(sourceOptionLabel("yandex_email")).toBe("Яндекс Почта");
    expect(sourceOptionLabel(UNKNOWN_SOURCE)).toBe("Источник недоступен");
  });
});
