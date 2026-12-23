// The revenue-change views shared by the Root Cause and AI Analyst pages. Every value is drawn as
// the API returned it: the bridge's last bar is R₁ from the API, not a sum computed here.
import { Chart } from "./Plot";
import { currencySymbol, money, segmentName } from "./format";
import { BarTable } from "./ui";

// Blue and rust stay apart for colour-blind readers; every bar also carries its signed value.
const UP = "#2f6db5";
const DOWN = "#c0533f";
const TOTAL = "#5b6779";

export interface BridgeValues {
  revenue0: number;
  volumeEffect: number;
  aovEffect: number;
  revenue1: number;
}

/** The effects are small next to the totals, so the axis is zoomed to the part that changes. */
export function bridgeRange(v: BridgeValues): [number, number] {
  const levels = [v.revenue0, v.revenue0 + v.volumeEffect, v.revenue1];
  const low = Math.min(...levels);
  const high = Math.max(...levels);
  const pad = Math.max((high - low) * 0.35, high * 0.005);
  return [Math.max(0, low - pad), high + pad];
}

export function BridgeChart({ values, subtitle, currency = "BRL", height }: {
  values: BridgeValues;
  subtitle: string;
  currency?: string;
  height?: number;
}) {
  const y = [values.revenue0, values.volumeEffect, values.aovEffect, values.revenue1];
  const range = bridgeRange(values);
  return (
    <Chart
      title="Revenue bridge"
      height={height}
      subtitle={`${subtitle}${range[0] > 0 ? " · axis does not start at zero" : ""}`}
      data={[
        {
          type: "waterfall",
          x: ["Baseline", "Volume effect", "AOV effect", "Current"],
          measure: ["absolute", "relative", "relative", "absolute"],
          y,
          text: y.map((v) => money(v, currency)),
          textposition: "outside",
          textfont: { size: 12 },
          constraintext: "none",
          cliponaxis: false,
          width: 0.5,
          increasing: { marker: { color: UP } },
          decreasing: { marker: { color: DOWN } },
          totals: { marker: { color: TOTAL } },
          connector: { line: { color: "#cbd2dc", width: 1 } },
          hoverinfo: "x+text",
        },
      ]}
      layout={{
        showlegend: false, hovermode: "closest",
        yaxis: { range, tickprefix: `${currencySymbol(currency)} `, tickformat: "~s" },
      }}
    />
  );
}

export function TrendChart({ title, subtitle, points, currency = "BRL" }: {
  title: string; subtitle: string; points: { month: string; value: number }[]; currency?: string;
}) {
  return (
    <Chart
      title={title}
      subtitle={subtitle}
      data={[{
        type: "bar", x: points.map((p) => `${p.month}-01`), y: points.map((p) => p.value),
        marker: { color: points.map((_, i) => (i === points.length - 1 ? UP : "#b9c6d8")) },
        text: points.map((p) => money(p.value, currency)), textposition: "none",
        hovertemplate: "%{text}<extra></extra>",
      }]}
      layout={{
        showlegend: false, bargap: 0.35,
        xaxis: { tickformat: "%b %Y", hoverformat: "%B %Y" },
        yaxis: { tickprefix: `${currencySymbol(currency)} `, tickformat: "~s" },
      }}
    />
  );
}

export interface ContributionRow {
  segment: string;
  delta: number;
  baseline: string;
  current: string;
  change: string;
  share: string;
}

/** Revenue change by segment, largest absolute change first, with the grouped "Other" row last. */
export function ContributionTable({ dimension, rows }: { dimension: string; rows: ContributionRow[] }) {
  const ordered = [...rows].sort((a, b) =>
    Number(a.segment === "Other") - Number(b.segment === "Other") || Math.abs(b.delta) - Math.abs(a.delta));
  return (
    <>
      <BarTable
        columns={[segmentName(dimension), "Baseline", "Current", "Change", "Share of change"]}
        barLabel="Decrease / increase"
        limit={6}
        rows={ordered.map((r) => ({
          key: r.segment,
          cells: [segmentName(r.segment, dimension), r.baseline, r.current, r.change, r.share],
          bar: r.delta,
        }))}
      />
      <p className="table-foot">A negative share means the segment moved against the total change.</p>
    </>
  );
}
