// Pure display helpers. Plotly needs a real browser, so the chart component is stubbed.
import { describe, expect, it, vi } from "vitest";
import { bridgeRange } from "../components/Charts";
import { ms, noteText, readable, rangeText, segmentName, splitSummary } from "../components/format";

vi.mock("../components/Plot", () => ({ Chart: () => null }));

describe("display text", () => {
  it("writes whole months and years by name, and other ranges as dates", () => {
    expect(rangeText("2018-08-01", "2018-08-31")).toBe("August 2018");
    expect(rangeText("2017-01-01", "2017-12-31")).toBe("2017");
    expect(rangeText("2018-01-29", "2018-02-28")).toBe("29 Jan 2018 to 28 Feb 2018");
  });

  it("changes periods and names but never amounts", () => {
    expect(readable("watches_gifts fell by -R$ 29,184.17 (-3.3%) in 2018-08-01 to 2018-08-31, from 2018-07."))
      .toBe("watches gifts fell by -R$ 29,184.17 (-3.3%) in August 2018, from July 2018.");
  });

  it("puts capability caveats in plain words", () => {
    expect(noteText("Tax is not available: tax data is none in this dataset (needs present)"))
      .toBe("Tax is not available because this dataset has no tax data");
  });

  it("writes times in milliseconds or seconds", () => {
    expect([ms(756), ms(21194.85), ms(null)]).toEqual(["756 ms", "21.2 s", "–"]);
  });

  it("names segments", () => {
    expect(segmentName("NE", "region")).toBe("Northeast (NE)");
    expect(segmentName("SP", "state")).toBe("SP");
    expect(segmentName("health_beauty", "category")).toBe("Health beauty");
  });

  it("splits a summary without breaking amounts", () => {
    expect(splitSummary("Revenue was R$ 1.5M in 2018. Orders rose.")).toEqual(["Revenue was R$ 1.5M in 2018.", "Orders rose."]);
    expect(splitSummary("One sentence.")).toEqual(["One sentence.", ""]);
  });

  it("zooms the bridge axis to the change but never below zero", () => {
    const [low, high] = bridgeRange({ revenue0: 878, volumeEffect: 26, aovEffect: -55, revenue1: 849 });
    expect(low).toBeGreaterThan(800);
    expect(high).toBeGreaterThan(904);
    expect(bridgeRange({ revenue0: 10, volumeEffect: 90, aovEffect: 0, revenue1: 100 })[0]).toBe(0);
  });
});
