/**
 * UI-only priority bands derived from the existing `AttentionItem.score` (0–100).
 * The backend does not define bands; thresholds are a frontend convention.
 */
export type PriorityBand = "critical" | "high" | "medium" | "low";

export interface PriorityBandInfo {
  id: PriorityBand;
  label: string;
  description: string;
  min: number;
}

export const PRIORITY_BANDS: readonly PriorityBandInfo[] = [
  { id: "critical", label: "Срочно", description: "Оценка 80–100", min: 80 },
  { id: "high", label: "Высокий", description: "Оценка 60–79", min: 60 },
  { id: "medium", label: "Средний", description: "Оценка 40–59", min: 40 },
  { id: "low", label: "Низкий", description: "Оценка 0–39", min: 0 },
];

export function priorityBand(score: number): PriorityBand {
  return (PRIORITY_BANDS.find((band) => score >= band.min) ?? PRIORITY_BANDS[PRIORITY_BANDS.length - 1]).id;
}

export function bandInfo(id: PriorityBand): PriorityBandInfo {
  return PRIORITY_BANDS.find((band) => band.id === id)!;
}

export function isPriorityBand(value: string): value is PriorityBand {
  return PRIORITY_BANDS.some((band) => band.id === value);
}
