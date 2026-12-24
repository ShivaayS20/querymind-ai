import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useApp } from "../components/AppContext";
import { Chart } from "../components/Plot";
import { Badge, Caveats, ErrorBox, Loading, NeedsDataset } from "../components/Status";
import { byUnit, currencySymbol, comparablePeriod, money, percent, periodText, segmentName } from "../components/format";
import { BarTable, Card, PageHeader, Stat, Stats } from "../components/ui";
import { useAsync } from "../components/useAsync";
import type { Kpi, Segment } from "../api/types";

/** The change on the previous period. All three KPIs (revenue, orders, AOV) are better when higher. */
function KpiNote({ kpi, currency }: { kpi: Kpi; currency: string }) {
  if (kpi.change === null) return <>No comparison available</>;
  const up = kpi.change >= 0;
  return (
    <>
      <span className={`delta ${kpi.change === 0 ? "" : up ? "delta-good" : "delta-bad"}`}>
        {kpi.change === 0 ? "" : up ? "▲ +" : "▼ "}{percent(kpi.change)}
      </span>{" "}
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
  const moneyAxis = { yaxis: { tickprefix: `${currencySymbol(currency)} `, tickformat: "~s", hoverformat: ",.2f" } };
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
          <Stats>
            {d.kpis.map((k) => (
              <Stat key={k.metric} label={`${k.display_name}${k.measure_used ? ` (${k.measure_used})` : ""}`}
                    value={byUnit(k.value, k.unit, currency)} note={<KpiNote kpi={k} currency={currency} />} />
            ))}
          </Stats>
          <Caveats items={d.caveats} />
          <Chart
            title={`Revenue by ${d.revenue_series.grain}`}
            subtitle={`${d.revenue_series.measure_used ?? "revenue"} · ${period}${
              grain !== "day" ? " · unusual days are marked when grouped by day"
              : !anomalies.data ? ""
              : anomalies.data.anomalies.length ? " · unusual days marked" : " · no unusual days found"}`}
            data={[
              {
                type: "scatter", mode: "lines", name: "Revenue", line: { width: 2 },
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
            layout={moneyAxis}
          />
          <div className="grid-2">
            {orders.data && (
              <Chart title="Orders" subtitle={`${orders.data.measure_used ?? "order volume"} · ${period}`} height={220}
                     data={[{ type: "scatter", mode: "lines", name: "Orders", line: { width: 2 },
                              x: (orders.data.series ?? []).map((p) => p.period),
                              y: (orders.data.series ?? []).map((p) => p.value) }]}
                     layout={{ yaxis: { rangemode: "tozero" } }} />
            )}
            {aov.data && (
              <Chart title="Average order value" subtitle={`${aov.data.measure_used ?? "AOV"} · ${period}`} height={220}
                     data={[{ type: "scatter", mode: "lines", name: "AOV", line: { width: 2 },
                              x: (aov.data.series ?? []).map((p) => p.period),
                              y: (aov.data.series ?? []).map((p) => p.value) }]}
                     layout={moneyAxis} />
            )}
            <Card title="Top categories" note={`${d.top_categories.measure_used ?? "revenue"} · ${period}`}>
              <SegmentTable name="category" segments={d.top_categories.segments} currency={currency} />
            </Card>
            <Card title="Revenue by region" note={`${d.regions.measure_used ?? "revenue"} · ${period}`}>
              <SegmentTable name="region" segments={d.regions.segments} currency={currency} />
            </Card>
          </div>
        </>
      )}
    </section>
  );
}
