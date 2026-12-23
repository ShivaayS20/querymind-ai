import { useCallback, useState } from "react";
import { api } from "../api/client";
import type { EvalSummary } from "../api/types";
import { SqlPanel } from "../components/AnswerView";
import { useApp } from "../components/AppContext";
import { Badge, ErrorBox, Loading, NeedsDataset } from "../components/Status";
import { dateTime, ms, percent } from "../components/format";
import { Card, Drawer, PageHeader, Stat, Stats } from "../components/ui";
import { useAsync } from "../components/useAsync";

const PAGE = 20;

function RunDetailView({ runId }: { runId: string }) {
  const run = useAsync(() => api.run(runId), [runId]);
  if (run.error) return <ErrorBox message={run.error} />;
  if (!run.data) return <Loading />;
  const r = run.data;
  return (
    <>
      <p><strong>{r.question ?? "No question: a direct API call"}</strong></p>
      {r.error && <ErrorBox message={r.error} />}
      <dl className="facts">
        <dt>Status</dt><dd><Badge value={r.status} /></dd>
        <dt>Route / intent</dt><dd>{r.route ?? "–"} / {r.intent ?? "–"}</dd>
        <dt>Total time</dt><dd>{ms(r.latency_ms)}</dd>
        {r.llm_model && (
          <><dt>Model</dt><dd>{r.llm_model} ({r.prompt_tokens ?? 0} + {r.completion_tokens ?? 0} tokens)</dd></>
        )}
        {r.verification && <><dt>Verification</dt><dd>{r.verification.passed ? "Passed" : "Failed"}</dd></>}
        <dt>Run id</dt><dd><code>{r.run_id}</code></dd>
      </dl>
      {r.steps.length > 0 && (
        <div>
          <h2 className="section-title">Steps ({r.steps.length})</h2>
          <div className="table-wrap">
            <table>
              <thead><tr><th>#</th><th>Step</th><th>Status</th><th className="num">Time</th></tr></thead>
              <tbody>
                {r.steps.map((s, i) => (
                  <tr key={s.step_id}>
                    <td className="muted">{i + 1}</td>
                    <td>{s.node}{s.attempt > 1 && ` (attempt ${s.attempt})`}
                        {s.error && <div className="error small">{s.error}</div>}</td>
                    <td><Badge value={s.status} /></td><td className="num">{ms(s.latency_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      <div>
        <h2 className="section-title">Queries ({r.queries.length})</h2>
        <SqlPanel queries={r.queries} />
      </div>
    </>
  );
}

function summaryRows(s: EvalSummary): [string, string][] {
  const rows: [string, string][] = [
    ["Questions passed", `${s.passed} / ${s.questions}`],
    ["SQL execution success", `${s.sql_execution_success.succeeded} / ${s.sql_execution_success.total} (${percent(s.sql_execution_success.rate)})`],
    ["Intent accuracy", `${s.intent_accuracy.correct} / ${s.intent_accuracy.total} (${percent(s.intent_accuracy.rate)})`],
    ["Metric-key accuracy", `${s.metric_key_accuracy.correct} / ${s.metric_key_accuracy.total} (${percent(s.metric_key_accuracy.rate)})`],
    ["First-draft unsupported-claim rate", percent(s.first_draft_unsupported_claim_rate.rate)],
    ["Unsupported numbers in final answers", String(s.final_unsupported_numbers)],
    ["Unavailable-metric handling", `${s.unavailable_handling.handled} / ${s.unavailable_handling.total}`],
    ["Latency p50 / p95 (all)", `${ms(s.latency_ms.all.p50)} / ${ms(s.latency_ms.all.p95)}`],
    ["Latency p50 / p95 (RCA)", `${ms(s.latency_ms.rca.p50)} / ${ms(s.latency_ms.rca.p95)}`],
    ["Unsafe SQL rejected", `${s.unsafe_sql_rejection.rejected} / ${s.unsafe_sql_rejection.total}`],
  ];
  for (const [cat, v] of Object.entries(s.numeric_correctness)) {
    rows.push([`Numeric correctness (${cat})`, `${v.correct} / ${v.total} (${percent(v.rate)})`]);
  }
  return rows;
}

function EvalRunView({ id }: { id: number }) {
  const run = useAsync(() => api.evalRun(id), [id]);
  if (run.error) return <ErrorBox message={run.error} />;
  if (!run.data) return <Loading />;
  const r = run.data;
  return (
    <>
      {r.summary && (
        <Stats>
          <Stat label="Questions passed" value={`${r.summary.passed} / ${r.summary.questions}`} />
          <Stat label="Unsupported numbers in answers" value={String(r.summary.final_unsupported_numbers)} />
          <Stat label="Root cause, 95% finish within" value={ms(r.summary.latency_ms.rca.p95)} />
          <Stat label="Unsafe SQL rejected"
                value={`${r.summary.unsafe_sql_rejection.rejected} / ${r.summary.unsafe_sql_rejection.total}`} />
        </Stats>
      )}
      <Card title={`Benchmark run ${r.eval_run_id}`}
            note={`${r.llm_model ?? "–"} · ${dateTime(r.started_at)} · commit ${r.git_commit ?? "–"}`}>
        {r.summary && (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Measure</th><th className="num">Result</th></tr></thead>
              <tbody>
                {summaryRows(r.summary).map(([k, v]) => <tr key={k}><td>{k}</td><td className="num">{v}</td></tr>)}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Card title="Results by question">
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Id</th><th>Category</th><th>Question</th><th>Result</th><th>Checks</th><th className="num">Time</th></tr>
            </thead>
            <tbody>
              {r.results.map((q) => (
                <tr key={q.question_id}>
                  <td className="muted">{q.question_id}</td><td>{q.category}</td><td>{q.question}</td>
                  <td><Badge value={q.passed ? "passed" : "failed"} /></td>
                  <td className="small muted">
                    {Object.entries(q.pass_flags).map(([k, v]) => `${k.replaceAll("_", " ")}: ${String(v)}`).join(", ")}
                  </td>
                  <td className="num">{ms(q.latency_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

export function Audit() {
  const { datasetId } = useApp();
  const [status, setStatus] = useState("");
  const [route, setRoute] = useState("");
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);
  const [runId, setRunId] = useState<string | null>(null);
  const [evalId, setEvalId] = useState<number | null>(null);
  const [tab, setTab] = useState<"runs" | "benchmark">("runs");
  const closeRun = useCallback(() => setRunId(null), []);
  const runs = useAsync(
    () => (datasetId ? api.runs(datasetId, { status, route, q: text, limit: PAGE, offset }) : null),
    [datasetId, status, route, text, offset]);
  const evals = useAsync(() => api.evalRuns(), []);

  if (!datasetId) return <NeedsDataset />;
  const page = runs.data;
  return (
    <section className="stack">
      <PageHeader title="Audit & Evaluation" description="Every question asked, how it was answered, and the benchmark results." />
      <div className="tabs" role="tablist">
        <button type="button" role="tab" aria-selected={tab === "runs"} onClick={() => setTab("runs")}>Run history</button>
        <button type="button" role="tab" aria-selected={tab === "benchmark"} onClick={() => setTab("benchmark")}>Benchmark</button>
      </div>
      {tab === "runs" && (
        <>
          <div className="actions">
            <label>Status
              <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
                <option value="">any</option>
                {["running", "succeeded", "failed", "rejected"].map((s) => <option key={s}>{s}</option>)}
              </select>
            </label>
            <label>Route
              <select value={route} onChange={(e) => { setRoute(e.target.value); setOffset(0); }}>
                <option value="">any</option>
                {["metric_lookup", "rca", "adhoc", "forecast", "anomaly", "unsupported", "clarification", "api", "agent"]
                  .map((r) => <option key={r}>{r}</option>)}
              </select>
            </label>
            <label>Question contains
              <input value={text} onChange={(e) => { setText(e.target.value); setOffset(0); }} />
            </label>
          </div>
          <ErrorBox message={runs.error} />
          {!page && runs.loading && <Loading />}
          {page && (
            <Card>
              <div className="table-wrap">
                <table className="clickable">
                  <thead><tr><th>Started</th><th>Question</th><th>Route</th><th>Status</th><th className="num">Time</th></tr></thead>
                  <tbody>
                    {page.items.map((r) => (
                      <tr key={r.run_id} onClick={() => setRunId(r.run_id)}
                          className={r.run_id === runId ? "selected" : ""}>
                        <td>{dateTime(r.started_at)}</td>
                        <td><button type="button" className="link">{r.question ?? "Direct API call"}</button></td>
                        <td>{r.route ?? "–"}</td>
                        <td><Badge value={r.status} /></td><td className="num">{ms(r.latency_ms)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="pager">
                <button type="button" className="secondary" disabled={offset === 0}
                        onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                  Previous
                </button>
                {page.total === 0 ? 0 : offset + 1}–{Math.min(offset + PAGE, page.total)} of {page.total}
                <button type="button" className="secondary" disabled={offset + PAGE >= page.total}
                        onClick={() => setOffset(offset + PAGE)}>
                  Next
                </button>
              </div>
            </Card>
          )}
        </>
      )}
      {tab === "benchmark" && (
        <>
          <ErrorBox message={evals.error} />
          {evals.data && evals.data.items.length === 0 && (
            <p className="muted">No benchmark run yet. Run <code>python -m eval.run_benchmark</code> in the api container.</p>
          )}
          {evals.data && evals.data.items.length > 0 && (
            <Card title="Benchmark runs" note="select a run to see its results">
              <div className="table-wrap">
                <table className="clickable">
                  <thead><tr><th>Id</th><th>Started</th><th>Commit</th><th>Model</th><th className="num">Passed</th></tr></thead>
                  <tbody>
                    {evals.data.items.map((e) => (
                      <tr key={e.eval_run_id} onClick={() => setEvalId(e.eval_run_id)}
                          className={e.eval_run_id === evalId ? "selected" : ""}>
                        <td><button type="button" className="link">Run {e.eval_run_id}</button></td>
                        <td>{dateTime(e.started_at)}</td><td>{e.git_commit ?? "–"}</td><td>{e.llm_model ?? "–"}</td>
                        <td className="num">{e.summary ? `${e.summary.passed} / ${e.summary.questions}` : "not finished"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
          {evalId !== null && <EvalRunView id={evalId} />}
        </>
      )}
      {runId && <Drawer title="Run detail" onClose={closeRun}><RunDetailView runId={runId} /></Drawer>}
    </section>
  );
}
