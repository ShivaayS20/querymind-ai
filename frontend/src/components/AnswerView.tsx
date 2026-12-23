// One AI Analyst answer, in reading order: the answer, the figures behind it, the evidence, then
// the technical details. Figures and charts come from the evidence list, never from sums made here.
import { useState } from "react";
import type { AskResponse, Evidence, QueryRow } from "../api/types";
import { BridgeChart, type ContributionRow, ContributionTable, TrendChart } from "./Charts";
import { ms, noteText, rangeText, readable, segmentName, splitSummary } from "./format";
import { Badge, Caveats } from "./Status";
import { BarTable, Card, Stat, Stats, Value } from "./ui";

function periodLabel(period: Record<string, unknown>): string {
  const parts: string[] = [];
  const entries = Object.entries(period);
  for (const [key, value] of entries) {
    if (value && typeof value === "object" && "start" in value && "end" in value) {
      const p = value as { start: string; end: string };
      const range = rangeText(p.start, p.end);
      parts.push(entries.length > 1 || key !== "current" ? `${range} (${key})` : range);
    } else if (typeof value === "string") {
      parts.push(`${key} ${readable(value)}`);
    } else {
      parts.push(`${key}: ${JSON.stringify(value)}`);
    }
  }
  return parts.join(", ") || "–";
}

/** The API sends exact decimals as strings; charts need numbers. */
function numeric(item: Evidence | undefined): number | null {
  return item === undefined || item.value === null ? null : Number(item.value);
}

const isMissing = (e: Evidence) => e.status === "not_available";

function EvidenceChip({ item, query, onShowQuery }: {
  item: Evidence;
  query: QueryRow | undefined;
  onShowQuery: (id: number) => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="chip" aria-expanded={open} onClick={() => setOpen(!open)}
              aria-label={`${item.id}: ${item.display}`} title={`${item.label}: ${item.display}`}>
        {item.id}
      </button>
      {open && (
        <span className="chip-detail">
          <strong>{readable(item.label)}</strong>: <Value text={item.display} />
          <br />
          Period: {periodLabel(item.period)}
          {item.measure_used && <><br />Measure: {item.measure_used}</>}
          {Object.keys(item.filters).length > 0 && <><br />Filters: {JSON.stringify(item.filters)}</>}
          {item.status !== "ok" && <><br />Status: <Badge value={item.status} /></>}
          <br />
          Source query:{" "}
          {item.source_query_id === null ? (
            "none"
          ) : (
            <button type="button" className="link" onClick={() => onShowQuery(item.source_query_id!)}>
              #{item.source_query_id}
              {query ? ` (${query.origin}${query.metric_key ? `, ${query.metric_key}` : ""})` : ""}
            </button>
          )}
        </span>
      )}
    </>
  );
}

export function SqlPanel({ queries, highlight }: { queries: QueryRow[]; highlight?: number | null }) {
  if (!queries.length) return <p className="muted">No SQL was executed for this answer.</p>;
  return (
    <div className="sql-list">
      {queries.map((q) => (
        <details key={q.query_id} open={highlight === q.query_id} id={`query-${q.query_id}`}>
          <summary>
            #{q.query_id} {q.node ?? q.origin}
            {q.metric_key ? ` · ${q.metric_key}` : ""} · {q.row_count ?? 0} rows
            {q.truncated ? " (truncated)" : ""} · {ms(q.latency_ms)} · validation{" "}
            <Badge value={q.validation_status} /> execution <Badge value={q.execution_status} />
          </summary>
          {q.rejection_reason && <p className="error">Rejected: {q.rejection_reason}</p>}
          {q.error && <p className="error">{q.error}</p>}
          <pre>{q.sql_text}</pre>
        </details>
      ))}
    </div>
  );
}

export function EvidenceTable({ evidence, onShowQuery }: {
  evidence: Evidence[]; onShowQuery: (id: number) => void;
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr><th>Id</th><th>Metric</th><th className="num">Value</th><th>Period</th><th>Status</th><th>Query</th></tr>
        </thead>
        <tbody>
          {evidence.map((e) => (
            <tr key={e.id}>
              <td className="muted">{e.id}</td>
              <td>{segmentName(readable(e.label))}</td>
              <td className="num"><Value text={e.display} /></td>
              <td>{periodLabel(e.period)}</td>
              <td>{isMissing(e) ? "No data recorded" : <Badge value={e.status} />}</td>
              <td>
                {e.source_query_id === null ? "–" : (
                  <button type="button" className="link" onClick={() => onShowQuery(e.source_query_id!)}>
                    #{e.source_query_id}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Total change, volume effect and AOV effect, then the segments behind the change. */
function RevenueChange({ evidence }: { evidence: Evidence[] }) {
  const totals = new Map(evidence.filter((e) => !Object.keys(e.filters).length).map((e) => [e.label, e]));
  const shown = (prefix: string) =>
    [...totals.values()].find((e) => e.label.startsWith(prefix))?.display ?? "not available";
  const ending = (suffix: string) => [...totals.values()].find((e) => e.label.endsWith(suffix))?.display;
  const base = totals.get("Revenue, baseline");
  const current = totals.get("Revenue, current");
  const change = totals.get("Revenue change");
  const [r0, r1, volume, aov] = [base, current, totals.get("Volume effect"), totals.get("AOV effect")].map(numeric);
  if (!base || !current) return null;

  const months = [...totals.values()].flatMap((e) => {
    const month = /^Revenue (\d{4}-\d{2})$/.exec(e.label)?.[1];
    const value = numeric(e);
    return month && value !== null ? [{ month, value }] : [];
  });
  const groups = new Map<string, Map<string, Partial<ContributionRow>>>();
  for (const e of evidence) {
    const { dimension, segment, within } = e.filters as {
      dimension?: string; segment?: string; within?: { dimension: string; segment: string };
    };
    if (!dimension || segment === undefined) continue;
    const field = e.label.endsWith(" revenue, baseline") ? "baseline"
      : e.label.endsWith(" revenue, current") ? "current"
      : e.label.endsWith(" revenue change") ? "change"
      : e.label.endsWith(" share of the change") ? "share" : null;
    if (!field) continue;
    const name = within
      ? `${segmentName(dimension)} within ${segmentName(within.segment, within.dimension)}|${dimension}`
      : `Contribution by ${segmentName(dimension).toLowerCase()}|${dimension}`;
    const rows = groups.get(name) ?? new Map<string, Partial<ContributionRow>>();
    const row = rows.get(segment) ?? { segment };
    row[field] = e.display;
    if (field === "change") row.delta = numeric(e) ?? 0;
    rows.set(segment, row);
    groups.set(name, rows);
  }
  const measure = change?.measure_used ?? "revenue";
  const basePeriod = periodLabel(base.period).replace(" (baseline)", "");
  const subtitle = `${measure} · ${basePeriod} → ${periodLabel(current.period)}`;
  const na = "not available";
  return (
    <>
      <Stats>
        <Stat label="Baseline revenue" value={base.display} note={basePeriod} />
        <Stat label="Current revenue" value={current.display} note={periodLabel(current.period)} />
        <Stat label="Total change" value={change?.display ?? na} note={shown("Revenue growth")} highlight />
        <Stat label="Volume effect" value={shown("Volume effect")}
              note={`Orders ${shown("Orders, baseline")} → ${shown("Orders, current")}`} />
        <Stat label="AOV effect" value={shown("AOV effect")}
              note={`Average order ${ending("AOV, baseline") ?? na} → ${ending("AOV, current") ?? na}`} />
      </Stats>
      <div className="grid-2">
        {r0 != null && r1 != null && volume != null && aov != null && (
          <BridgeChart values={{ revenue0: r0, volumeEffect: volume, aovEffect: aov, revenue1: r1 }}
                       subtitle={subtitle} />
        )}
        {months.length > 2 && (
          <TrendChart title="Monthly revenue" points={months}
                      subtitle={`${measure} · ${readable(months[0]!.month)} to ${readable(months[months.length - 1]!.month)}`} />
        )}
      </div>
      {[...groups.entries()].map(([name, rows]) => (
        <Card key={name} title={name.split("|")[0]!} note={measure}>
          <ContributionTable dimension={name.split("|")[1]!}
            rows={[...rows.values()].map((r) => ({
              segment: r.segment!, delta: r.delta ?? 0, baseline: r.baseline ?? na, current: r.current ?? na,
              change: r.change ?? na, share: r.share ?? na,
            }))} />
        </Card>
      ))}
    </>
  );
}

/** Evidence with one filter set per row ("state=SP: order_volume") read back into a table. */
function resultTable(evidence: Evidence[]) {
  const rows = new Map<string, Map<string, Evidence>>();
  const measures: string[] = [];
  const keys = Object.keys(evidence[0]?.filters ?? {});
  if (!keys.length) return null;
  for (const e of evidence) {
    if (Object.keys(e.filters).join() !== keys.join()) return null;
    const label = /^.+=.*?: (.+)$/.exec(e.label)?.[1] ?? e.label.split(", ")[0]!;
    if (!measures.includes(label)) measures.push(label);
    const id = JSON.stringify(e.filters);
    const row = rows.get(id) ?? new Map<string, Evidence>();
    if (row.has(label)) return null;
    row.set(label, e);
    rows.set(id, row);
  }
  if (rows.size < 2) return null;
  const main = measures[0]!;
  return {
    columns: [keys.map((k) => segmentName(k)).join(" / "), ...measures.map((m) => segmentName(m))],
    barLabel: measures.length > 1 ? segmentName(main) : "", // one measure: the column beside it names it
    rows: [...rows.values()].map((row) => {
      const first = [...row.values()][0]!;
      return {
        key: first.id,
        cells: [
          keys.map((k) => segmentName(readable(String(first.filters[k])), k)).join(" / "),
          ...measures.map((m) => row.get(m)?.display ?? "–"),
        ],
        bar: numeric(row.get(main)),
      };
    }),
  };
}

export function AnswerView({ result, question, latencyMs }: {
  result: AskResponse; question?: string | null; latencyMs?: number | null;
}) {
  const [highlight, setHighlight] = useState<number | null>(null);
  const [showDetails, setShowDetails] = useState(false);
  const { answer, evidence, queries, verification: v } = result;
  const byId = new Map(evidence.map((e) => [e.id, e]));
  const queryById = new Map(queries.map((q) => [q.query_id, q]));
  const showQuery = (id: number) => {
    setShowDetails(true);
    setHighlight(id);
  };
  const [headline, explanation] = splitSummary(readable(answer.summary));
  const isRca = result.route === "rca";
  const table = isRca ? null : resultTable(evidence);
  // When nothing is available, the answer already says so; a list repeating it adds nothing.
  const nothingAvailable = evidence.length > 0 && evidence.every(isMissing);
  const findings = !nothingAvailable && answer.findings.length > 0 && (
    <ol className="findings">
      {answer.findings.map((f, i) => (
        <li key={i}>
          {noteText(f.text)}{" "}
          {f.evidence_ids.map((id) => {
            const item = byId.get(id);
            return item ? (
              <EvidenceChip key={id} item={item} onShowQuery={showQuery}
                            query={item.source_query_id === null ? undefined
                                   : queryById.get(item.source_query_id)} />
            ) : (
              <span key={id} className="chip">{id}</span>
            );
          })}
        </li>
      ))}
    </ol>
  );
  return (
    <article className="card answer">
      <header className="answer-head">
        {question && <h2>{question}</h2>}
        <span className="muted small">
          {result.status !== "succeeded" && <Badge value={result.status} />}
          {v && (v.passed ? "Figures verified" : "Figures not verified")}
          {latencyMs != null && ` · ${(latencyMs / 1000).toFixed(1)} s`}
        </span>
      </header>
      <div className="answer-body stack">
        <p className="headline">{headline}</p>
        {explanation && <p className="explain">{explanation}</p>}
        <Caveats items={answer.caveats} />
        {isRca && findings && <div><h3 className="section-title">Key findings</h3>{findings}</div>}
        {isRca && <RevenueChange evidence={evidence} />}
        {table && <BarTable {...table} limit={10} />}
        {!isRca && !table && findings && evidence.length > 1 && (
          <div><h3 className="section-title">Key findings</h3>{findings}</div>
        )}
        {!isRca && !table && evidence.length > 0 && (
          <div>
            <h3 className="section-title">Evidence</h3>
            <EvidenceTable evidence={evidence} onShowQuery={showQuery} />
          </div>
        )}
      </div>
      {(table || (!isRca && evidence.length === 1)) && findings && (
        <details className="disclosure">
          <summary>Findings and sources ({answer.findings.length})</summary>
          {findings}
        </details>
      )}
      {(isRca || table) && evidence.length > 0 && (
        <details className="disclosure">
          <summary>All evidence ({evidence.length} values)</summary>
          <EvidenceTable evidence={evidence} onShowQuery={showQuery} />
        </details>
      )}
      <details className="disclosure" open={showDetails}
               onToggle={(e) => setShowDetails((e.target as HTMLDetailsElement).open)}>
        <summary>SQL and execution details ({queries.length} {queries.length === 1 ? "query" : "queries"})</summary>
        <p className="muted small">
          Route {result.route ?? "–"} · status {result.status}
          {v && ` · verification ${v.passed ? "passed" : "failed"}`}
          {v?.fallback && ` (template answer: ${v.fallback})`} · run {result.run_id}
        </p>
        <SqlPanel queries={queries} highlight={highlight} />
      </details>
    </article>
  );
}
