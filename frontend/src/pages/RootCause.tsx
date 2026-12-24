import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { RcaFactor, RcaResult, RcaSegment } from "../api/types";
import { useApp } from "../components/AppContext";
import { BridgeChart, ContributionTable } from "../components/Charts";
import { Caveats, ErrorBox, Loading, NeedsDataset } from "../components/Status";
import { count, money, monthEnd, noteText, percent, periodText, previousMonth, readable, segmentName } from "../components/format";
import { Card, Empty, PageHeader, Stat, Stats, Value } from "../components/ui";
import { errorText, useAsync } from "../components/useAsync";

/** Every month start between two dates, inclusive. */
function monthsBetween(start: string, end: string): string[] {
  const out: string[] = [];
  let [y, m] = start.split("-").map(Number) as [number, number];
  const [ey, em] = end.split("-").map(Number) as [number, number];
  while (y < ey || (y === ey && m <= em)) {
    out.push(`${y}-${String(m).padStart(2, "0")}-01`);
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
  return out;
}

function MonthPicker({ label, value, months, complete, onChange }: {
  label: string; value: string; months: string[]; complete: Set<string>;
  onChange: (v: string) => void;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {months.map((m) => (
          <option key={m} value={m}>
            {m.slice(0, 7)} {complete.has(m) ? "✓ complete" : "(partial)"}
          </option>
        ))}
      </select>
    </label>
  );
}

function FactorTable({ factors, currency }: { factors: RcaFactor[]; currency: string }) {
  if (factors.length === 0) return <p className="muted">None.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr><th>#</th><th>Segment</th><th>Dimension</th><th className="num">Change</th><th className="num">Share of change</th></tr>
        </thead>
        <tbody>
          {factors.map((f, i) => (
            <tr key={`${f.dimension}-${f.segment}`}>
              <td className="muted">{i + 1}</td><td>{segmentName(f.segment, f.dimension)}</td>
              <td>{segmentName(f.dimension)}</td>
              <td className="num">{money(f.delta, currency)}</td>
              <td className="num"><Value text={percent(f.share)} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SegmentCard({ title, note, dimension, segments, currency }: {
  title: string; note: string; dimension: string; segments: RcaSegment[]; currency: string;
}) {
  return (
    <Card title={title} note={note}>
      <ContributionTable dimension={dimension}
        rows={segments.map((x) => ({
          segment: x.segment, delta: x.delta, baseline: money(x.revenue0, currency),
          current: money(x.revenue1, currency), change: money(x.delta, currency), share: percent(x.share),
        }))} />
    </Card>
  );
}

function RcaView({ r, currency }: { r: RcaResult; currency: string }) {
  const t = r.totals;
  const measure = r.measure_used ?? "revenue";
  const sub = `${measure} · ${periodText(r.baseline)} → ${periodText(r.current)}`;
  const drill = r.drilldown;
  const c = r.cancellations;
  return (
    <>
      <Stats>
        <Stat label="Baseline revenue" value={money(t.revenue0, currency)} note={periodText(r.baseline)} />
        <Stat label="Current revenue" value={money(t.revenue1, currency)} note={periodText(r.current)} />
        <Stat label="Total change" value={money(t.delta_revenue, currency)} note={percent(t.growth)} highlight />
        <Stat label="Volume effect" value={money(t.volume_effect, currency)}
              note={`Orders ${count(t.orders0)} → ${count(t.orders1)}`} />
        <Stat label="AOV effect" value={money(t.aov_effect, currency)}
              note={`Average order ${money(t.aov0, currency)} → ${money(t.aov1, currency)}`} />
      </Stats>
      <Caveats items={r.caveats} />
      <div className="grid-2">
        <BridgeChart subtitle={sub} currency={currency} height={400}
                     values={{ revenue0: t.revenue0, volumeEffect: t.volume_effect,
                               aovEffect: t.aov_effect, revenue1: t.revenue1 }} />
        <Card title="Ranked contributing factors" note="moved with the total change">
          <FactorTable factors={r.contributors} currency={currency} />
        </Card>
      </div>
      {r.contributions.map((x) => (
        <SegmentCard key={x.dimension} title={`Contribution by ${segmentName(x.dimension).toLowerCase()}`} note={sub}
                     dimension={x.dimension} currency={currency}
                     segments={[...x.segments, ...(x.other ? [x.other] : [])]} />
      ))}
      {drill.triggered && drill.segments && drill.parent && drill.dimension ? (
        <SegmentCard title={`Drill-down: ${segmentName(drill.parent.segment, drill.parent.dimension)} by ${drill.dimension}`}
                     note={readable(drill.reason)} dimension={drill.dimension} segments={drill.segments}
                     currency={currency} />
      ) : (
        <Card title="Drill-down"><p className="muted">Not needed: {readable(drill.reason)}.</p></Card>
      )}
      <div className="grid-2">
        <Card title="Offsetting segments" note="moved against the total change">
          <FactorTable factors={r.offsets} currency={currency} />
        </Card>
        <div className="stack">
          <Card title="Historical context">
            <p>{r.history.status === "ok" ? `This change is the ${r.history.label}.` : r.history.reason}</p>
          </Card>
          <Card title="Cancellations and refunds">
            <div className="table-wrap">
              <table>
                <thead><tr><th>Measure</th><th className="num">Baseline</th><th className="num">Current</th></tr></thead>
                <tbody>
                  <tr><td>Cancellation rate</td><td className="num"><Value text={percent(c.rate0)} /></td>
                      <td className="num"><Value text={percent(c.rate1)} /></td></tr>
                  <tr><td>Cancelled orders</td><td className="num"><Value text={count(c.cancelled0)} /></td>
                      <td className="num"><Value text={count(c.cancelled1)} /></td></tr>
                  {r.refunds.status !== "ok" && (
                    <tr><td>Refunds</td><td className="num"><Value text="not available" /></td>
                        <td className="num"><Value text="not available" /></td></tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="table-foot">
              {r.refunds.status === "ok" ? "Refund figures are in the evidence of this run."
                : noteText(`Refunds are not available: ${(r.refunds.missing ?? ["no refund data"]).join("; ")}`)}
            </p>
          </Card>
        </div>
      </div>
    </>
  );
}

export function RootCause() {
  const { datasetId } = useApp();
  const detail = useAsync(() => (datasetId ? api.dataset(datasetId) : null), [datasetId]);
  const [current, setCurrent] = useState("");
  const [baseline, setBaseline] = useState("");
  const [result, setResult] = useState<RcaResult | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const d = detail.data;
  const complete = useMemo(() => new Set(d?.complete_months ?? []), [d]);
  const months = useMemo(
    () => (d?.coverage_start && d.coverage_end ? monthsBetween(d.coverage_start, d.coverage_end) : []),
    [d]);

  useEffect(() => {
    const last = d?.complete_months?.[d.complete_months.length - 1];
    if (last) {
      setCurrent(last);
      setBaseline(previousMonth(last));
    }
    setResult(null);
  }, [d]);

  async function run() {
    if (!datasetId || !current || !baseline) return;
    setRunning(true);
    setError(null);
    try {
      setResult(await api.rca(datasetId,
        { start: current, end: monthEnd(current) },
        { start: baseline, end: monthEnd(baseline) }));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setRunning(false);
    }
  }

  if (!datasetId) return <NeedsDataset />;
  return (
    <section className="stack">
      <PageHeader title="Root Cause" description="Break a revenue change into its volume, order value and segment effects.">
        <MonthPicker label="Current month" value={current} months={months} complete={complete}
                     onChange={setCurrent} />
        <MonthPicker label="Baseline month" value={baseline} months={months} complete={complete}
                     onChange={setBaseline} />
        <button type="button" onClick={() => void run()} disabled={running || !current}>
          {running ? "Analysing…" : "Analyse"}
        </button>
      </PageHeader>
      <ErrorBox message={detail.error ?? error} />
      {running && <Loading what="Running the root-cause analysis" />}
      {!result && !running && (
        <Empty title="Choose two months and select Analyse">
          Complete months are marked ✓. A partial month covers only some days, so its totals are not comparable.
        </Empty>
      )}
      {result && <RcaView r={result} currency={d?.currency ?? "BRL"} />}
    </section>
  );
}
