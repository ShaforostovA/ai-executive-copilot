import { describe, expect, it } from "vitest";
import { bandInfo, isPriorityBand, priorityBand } from "./priority";

describe("priority bands", () => {
  it.each([
    [100, "critical"], [80, "critical"], [79, "high"], [60, "high"],
    [59, "medium"], [40, "medium"], [39, "low"], [0, "low"],
  ])("maps score %i to %s", (score, band) => {
    expect(priorityBand(score)).toBe(band);
  });

  it("exposes labels and validates ids", () => {
    expect(bandInfo("critical").label).toBe("Срочно");
    expect(isPriorityBand("high")).toBe(true);
    expect(isPriorityBand("urgent")).toBe(false);
  });
});
