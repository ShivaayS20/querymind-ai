import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useApp } from "../components/AppContext";
import { Donut, donutParts } from "../components/Donut";
import { Chart } from "../components/Plot";
import { Badge, Caveats, ErrorBox, Loading, NeedsDataset } from "../components/Status";
import { byUnit, comparablePeriod, money, moneyAxis, periodText, segmentName } from "../components/format";
import { BarTable, Card, Delta, KpiCard, PageHeader } from "../components/ui";
import { useAsync } from "../components/useAsync";
import type { Kpi, MetricResult, Segment } from "../api/types";

/** The change on the previous period. All three KPIs (revenue, orders, AOV) are better when higher. */
function KpiNote({ kpi, currency }: { kpi: Kpi; currency: string }) {
  if (kpi.change === null) return <>No comparison available</>;
  return (
    <>
      <Delta value={kpi.change} />{" "}
      from {byUnit(kpi.previous, kpi.unit, currency)}
      {kpi.status !== "ok" && <> <Badge value={kpi.status} /></>}
    </>
  );
}

function SegmentTable({ name, segments, currency }: { name: string; segments: Segment[]; currency: string }) {
  if (!segments.length) return <p><span className="na">Not recorded</span> This dataset has no {name} data.</p>;
  return (
    <BarTable columns={[segmentName(name), "Revenue"]} barLabel="" limit={10}
              rows={segments.map((x) => ({
                key: x.segment, cells: [segmentName(x.segment, name), money(x.value, currency)], bar: x.value,
              }))} />
  );
}

/** Revenue by region as a ring; the full table stays one click away when parts are grouped. */
function RegionShare({ segments, currency }: { segments: Segment[]; currency: string }) {
  const parts = donutParts(segments);
  if (!parts) return <SegmentTable name="region" segments={segments} currency={currency} />;
  return (
    <>
      <Donut parts={parts} dimension="region" currency={currency} />
      {segments.length > parts.length && (
        <details>
          <summary className="muted small">All {segments.length} regions</summary>
          <SegmentTable name="region" segments={segments} currency={currency} />
        </details>
      )}
    </>
  );
}

/** One metric over time, as a small line chart. */
function SeriesChart({ title, name, result, label, period, layout, height }: {
  title: string; name: string; result: MetricResult | null; label: string; period: string;
  layout: Record<string, unknown>; height: number;
}) {
  if (!result) return null;
  const points = result.series ?? [];
  return (
    <Chart title={title} subtitle={`${result.measure_used ?? label} · ${period}`} height={height} layout={layout}
           data={[{ type: "scatter", mode: "lines", name, line: { width: 2 },
                    x: points.map((p) => p.period), y: points.map((p) => p.value) }]} />
  );
}

export function Dashboard() {
  const { datasetId } = useApp();
  const detail = useAsync(() => (datasetId ? api.dataset(datasetId) : null), [datasetId]);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [grain, setGrain] = useState("day");

  // Default range: up to six complete months that can be compared with the period before them.
  useEffect(() => {
    const d = detail.data;
    if (!d) return;
    const [from, to] = comparablePeriod(d.complete_months ?? [], d.coverage_start) ?? [];
    setStart(from ?? d.coverage_start ?? "");
    setEnd(to ?? d.coverage_end ?? "");
  }, [detail.data]);

  const ready = Boolean(datasetId && start && end);
  const dash = useAsync(() => (ready ? api.dashboard(datasetId!, start, end, grain) : null),
                        [datasetId, start, end, grain]);
  const orders = useAsync(
    () => (ready ? api.metric(datasetId!, "order_volume", { start, end, grain }) : null),
    [datasetId, start, end, grain]);
  const aov = useAsync(() => (ready ? api.metric(datasetId!, "aov", { start, end, grain }) : null),
                       [datasetId, start, end, grain]);
  const anomalies = useAsync(() => (ready ? api.anomalies(datasetId!, start, end) : null),
                             [datasetId, start, end]);

  if (!datasetId) return <NeedsDataset />;
  const d = dash.data;
  const currency = detail.data?.currency ?? "BRL";
  const period = d ? periodText(d.period) : "";
  // Charts are as tall as the list beside them.
  const mainHeight = 300 + 42 * Math.max(0, Math.min(d?.regions.segments.length ?? 0, 5) - 2);
  const smallHeight = 240 + 30 * Math.max(0, (d?.top_categories.segments.length ?? 0) - 6);
  const amounts = { yaxis: { ...moneyAxis(currency), hoverformat: ",.2f" } };
  return (
    <section className="stack">
      <PageHeader title="Dashboard"
                  description={d ? (d.kpis.some((k) => k.change !== null)
                    ? `${period}, compared with ${periodText(d.previous_period)}` : period) : "Key sales metrics for the selected period"}>
        <label>From <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>To <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <label>
          Group by
          <select value={grain} onChange={(e) => setGrain(e.target.value)}>
            <option value="day">Day</option>
            <option value="week">Week</option>
            <option value="month">Month</option>
          </select>
        </label>
      </PageHeader>
      <ErrorBox message={detail.error ?? dash.error} />
      {dash.loading && <Loading what="Computing metrics" />}
      {d && (
        <>
          <div className="kpis">
            {d.kpis.map((k, i) => (
              <KpiCard key={k.metric} icon={k.metric} main={i === 0}
                       label={`${k.display_name}${k.measure_used ? ` (${k.measure_used})` : ""}`}
                       value={byUnit(k.value, k.unit, currency)} note={<KpiNote kpi={k} currency={currency} />} />
            ))}
            <KpiCard icon="anomaly" label="Unusual days"
                     value={anomalies.data ? String(anomalies.data.anomalies.length) : "–"}
                     note={anomalies.error ? "Could not be checked" : "Daily revenue far from its usual level"} />
          </div>
          <Caveats items={d.caveats} />
          <div className="grid-main">
            <Chart
              title={`Revenue by ${d.revenue_series.grain}`}
              height={mainHeight}
              subtitle={`${d.revenue_series.measure_used ?? "revenue"} · ${period}${
                grain !== "day" ? " · unusual days are marked when grouped by day"
                : !anomalies.data ? ""
                : anomalies.data.anomalies.length ? " · unusual days marked" : " · no unusual days found"}`}
              data={[
                {
                  type: "scatter", mode: "lines", name: "Revenue", line: { width: 2 },
                  fill: "tozeroy", fillcolor: "rgba(59, 91, 208, 0.10)",
                  x: d.revenue_series.points.map((p) => p.period),
                  y: d.revenue_series.points.map((p) => p.value),
                },
                ...(grain === "day" && anomalies.data?.anomalies.length
                  ? [{
                      type: "scatter", mode: "markers", name: "Unusual day",
                      x: anomalies.data.anomalies.map((a) => a.date),
                      y: anomalies.data.anomalies.map((a) => a.value),
                      marker: { color: "#c97c1d", size: 9, line: { color: "#fff", width: 2 } },
                      text: anomalies.data.anomalies.map((a) => `${a.direction}, z ${a.z ?? "n/a"}`),
                      hovertemplate: "%{text}",
                    }]
                  : []),
              ]}
              layout={amounts}
            />
            <Card title="Revenue by region" note={d.regions.measure_used ?? "revenue"}>
              <RegionShare segments={d.regions.segments} currency={currency} />
            </Card>
          </div>
          <div className="grid-3">
            <Card title="Top categories" note={`${d.top_categories.measure_used ?? "revenue"} · ${period}`}>
              <SegmentTable name="category" segments={d.top_categories.segments} currency={currency} />
            </Card>
            <SeriesChart title="Orders" name="Orders" result={orders.data} label="order volume" period={period}
                         layout={{ yaxis: { rangemode: "tozero" } }} height={smallHeight} />
            <SeriesChart title="Average order value" name="AOV" result={aov.data} label="AOV" period={period}
                         layout={amounts} height={smallHeight} />
          </div>
        </>
      )}
    </section>
  );
}
