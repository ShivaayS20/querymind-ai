import { describe, expect, it } from "vitest";
import { donutParts } from "../components/Donut";

const seg = (segment: string, value: number | null) => ({ segment, value });

describe("donutParts", () => {
  it("orders the parts and gives each its share", () => {
    const parts = donutParts([seg("S", 25), seg("SE", 75)])!;
    expect(parts.map((p) => [p.name, p.share])).toEqual([["SE", 0.75], ["S", 0.25]]);
  });

  it("groups everything after the four largest, and the shares still add up", () => {
    const parts = donutParts([40, 20, 15, 10, 9, 6].map((v, i) => seg(`r${i}`, v)))!;
    expect(parts.map((p) => p.name)).toEqual(["r0", "r1", "r2", "r3", "Other (2)"]);
    expect(parts[4]!.value).toBe(15);
    expect(parts.reduce((sum, p) => sum + p.share, 0)).toBeCloseTo(1);
  });

  it("is not used for negative or empty totals", () => {
    expect(donutParts([seg("a", 10), seg("b", -2)])).toBeNull();
    expect(donutParts([])).toBeNull();
  });
});
