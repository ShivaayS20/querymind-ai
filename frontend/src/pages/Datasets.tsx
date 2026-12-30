import { type FormEvent, useEffect, useState } from "react";
import { api } from "../api/client";
import type { DatasetSummary } from "../api/types";
import { useApp } from "../components/AppContext";
import { SalesUpload } from "../components/SalesUpload";
import { Badge, Caveats, ErrorBox, Loading } from "../components/Status";
import { count, dateTime, money, rangeText, readable, segmentName } from "../components/format";
import { Card, Empty, PageHeader, Value } from "../components/ui";
import { errorText, useAsync } from "../components/useAsync";

const ACTIVE = new Set(["uploaded", "validating", "queued", "loading", "running"]);
const isActive = (d: DatasetSummary) =>
  ACTIVE.has(d.status) || ACTIVE.has(d.job_status ?? "");

/** The original demo data: six linked CSV files, recognised by their headers. */
function OlistUpload({ onUploaded }: { onUploaded: (id: number) => void }) {
  const [name, setName] = useState("Olist");
  const [files, setFiles] = useState<FileList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!files?.length) return;
    const form = new FormData();
    form.append("name", name);
    form.append("profile", "olist_v1");
    for (const file of Array.from(files)) form.append("files", file);
    setBusy(true);
    setError(null);
    try {
      const { dataset_id } = await api.upload(form);
      onUploaded(dataset_id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Upload the Olist CSV files" note="cleaning, checks and loading run automatically">
      <form className="actions" onSubmit={submit}>
        <label>Name <input value={name} onChange={(e) => setName(e.target.value)} required /></label>
        <label>
          Files (the six Olist CSVs)
          <input type="file" multiple accept=".csv" onChange={(e) => setFiles(e.target.files)} />
        </label>
        {files && <p className="muted small">{files.length} file(s) selected</p>}
        <ErrorBox message={error} />
        <button type="submit" disabled={busy || !files?.length}>{busy ? "Uploading…" : "Upload"}</button>
      </form>
    </Card>
  );
}

function DatasetDetailView({ id, onChanged }: { id: number; onChanged: () => void }) {
  const detail = useAsync(() => api.dataset(id), [id]);
  const quality = useAsync(() => api.quality(id), [id]);
  const { readOnly } = useApp();
  const [retryError, setRetryError] = useState<string | null>(null);
  const d = detail.data;

  // Refresh this view while its job is still active.
  useEffect(() => {
    if (!d || !ACTIVE.has(d.status)) return;
    const timer = setInterval(() => {
      detail.reload();
      quality.reload();
    }, 2000);
    return () => clearInterval(timer);
  }, [d, detail.reload, quality.reload]);

  async function retry() {
    setRetryError(null);
    try {
      await api.retry(id);
      detail.reload();
      onChanged();
    } catch (err) {
      setRetryError(errorText(err));
    }
  }

  if (detail.error) return <ErrorBox message={detail.error} />;
  if (!d) return <Loading />;
  const currency = d.currency ?? "BRL";
  return (
    <>
      <Card title={`#${d.dataset_id} ${d.name}`} note={<Badge value={d.status} />}>
        <dl className="facts">
          <dt>Period covered</dt>
          <dd>{d.coverage_start && d.coverage_end ? rangeText(d.coverage_start, d.coverage_end) : "–"}</dd>
          <dt>Complete months</dt>
          <dd>
            {d.complete_months?.length
              ? `${d.complete_months.length} (${readable(d.complete_months[0]!.slice(0, 7))} to ${readable(d.complete_months[d.complete_months.length - 1]!.slice(0, 7))})`
              : "–"}
          </dd>
          <dt>Optional data</dt>
          <dd>
            {d.capabilities
              ? Object.entries(d.capabilities).map(([k, v]) => (
                  <span key={k} className="cap">
                    {segmentName(k)}: {v === "unknown" ? <span className="na">Not recorded</span> : <Badge value={v} />}
                  </span>
                ))
              : "–"}
          </dd>
          <dt>Loading job</dt>
          <dd>
            {d.job ? (
              <>
                <Badge value={d.job.status} /> stage {d.job.stage ?? "–"} · attempt {d.job.attempt} of{" "}
                {d.job.max_attempts}
                {d.job.error_message && <span className="error"> · {d.job.error_message}</span>}
              </>
            ) : "–"}
          </dd>
        </dl>
        {d.status === "failed" && !readOnly && (
          <p className="table-foot">
            <button type="button" onClick={retry}>Retry ingestion</button>
          </p>
        )}
        <ErrorBox message={retryError} />
      </Card>
      <Card title="Files">
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Table</th><th>File</th><th className="num">Rows read</th><th className="num">Loaded</th><th className="num">Rejected</th></tr>
            </thead>
            <tbody>
              {d.files.map((f) => (
                <tr key={f.logical_table}>
                  <td>{segmentName(f.logical_table)}</td><td>{f.original_filename}</td>
                  <td className="num"><Value text={count(f.rows_read)} /></td>
                  <td className="num"><Value text={count(f.rows_loaded)} /></td>
                  <td className="num"><Value text={count(f.rows_rejected)} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Data quality checks">
        {quality.data && quality.data.checks.length === 0 && <p className="muted">No issues recorded.</p>}
        {quality.data && quality.data.checks.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Check</th><th>Table</th><th>Column</th><th>Severity</th><th className="num">Rows</th><th>Action</th></tr>
              </thead>
              <tbody>
                {quality.data.checks.flatMap((c) =>
                  c.issues.map((issue, i) => (
                    <tr key={`${c.check_name}-${i}`}>
                      <td>{segmentName(c.check_name)}</td><td>{issue.logical_table ?? "–"}</td>
                      <td>{issue.column_name ?? "–"}</td><td><Badge value={issue.severity} /></td>
                      <td className="num">{issue.affected_rows === null ? "–" : count(issue.affected_rows)}</td>
                      <td>{issue.action_taken ? segmentName(issue.action_taken) : "–"}</td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {d.source_profile === "olist_v1" && <Card title="Payment reconciliation" note="items + freight compared with payments">
        {quality.data && (
          <div className="stack">
            {quality.data.reconciliation.warning && (
              <Caveats items={["The dataset-level reconciliation raised a warning."]} />
            )}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Class</th><th>Severity</th><th className="num">Orders</th><th className="num">Absolute difference</th><th className="num">Net difference</th></tr>
                </thead>
                <tbody>
                  {quality.data.reconciliation.classes.map((c, i) => (
                    <tr key={`${c.class}-${c.severity}-${i}`}>
                      <td>{segmentName(c.class)}</td><td><Badge value={c.severity} /></td>
                      <td className="num">{count(c.orders)}</td>
                      <td className="num"><Value text={money(c.abs_diff_amount, currency)} /></td>
                      <td className="num"><Value text={money(c.sum_diff, currency)} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </Card>}
    </>
  );
}

export function Datasets() {
  const { datasets, datasetId, readOnly, refreshDatasets, setDatasetId } = useApp();
  const [selected, setSelected] = useState<number | null>(null);

  // Poll the list every 2 s while any dataset is still being ingested.
  const anyActive = datasets.some(isActive);
  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(() => void refreshDatasets(), 2000);
    return () => clearInterval(timer);
  }, [anyActive, refreshDatasets]);

  const uploaded = (id: number) => {
    setSelected(id);
    void refreshDatasets();
  };

  return (
    <section className="stack">
      <PageHeader title="Datasets" description="Upload sales data and review how it was loaded and checked." />
      {readOnly ? (
        <p className="muted">
          The demo is view-only, so uploads are switched off. Select a dataset to see how its file was
          loaded and checked.
        </p>
      ) : (
        <>
          <SalesUpload onUploaded={uploaded} />
          <details>
            <summary className="muted">Upload the Olist demo files instead</summary>
            <div className="table-foot"><OlistUpload onUploaded={uploaded} /></div>
          </details>
        </>
      )}
      {datasets.length === 0 ? <Empty title="No datasets yet">Upload a sales file to begin.</Empty> : (
        <Card title="All datasets" note="select one to see its files and checks">
          <div className="table-wrap">
            <table className="clickable">
              <thead>
                <tr><th>Id</th><th>Name</th><th>Status</th><th>Job stage</th><th>Created</th><th>Ready</th><th>Analysis</th></tr>
              </thead>
              <tbody>
                {datasets.map((d) => (
                  <tr key={d.dataset_id} onClick={() => setSelected(d.dataset_id)}
                      className={selected === d.dataset_id ? "selected" : ""}>
                    <td className="muted">{d.dataset_id}</td>
                    <td><button type="button" className="link">{d.name}</button></td>
                    <td><Badge value={d.status} /></td>
                    <td>{d.job_stage ?? "–"}{isActive(d) && " (updating)"}</td>
                    <td>{dateTime(d.created_at)}</td><td>{dateTime(d.ready_at)}</td>
                    <td>
                      {d.dataset_id === datasetId ? "In use" : d.status === "ready" && (
                        <button type="button" className="link"
                                onClick={(e) => { e.stopPropagation(); setDatasetId(d.dataset_id); }}>
                          Use this dataset
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {selected !== null && (
        <DatasetDetailView key={`${selected}-${datasets.find((d) => d.dataset_id === selected)?.status}`}
                           id={selected} onChanged={() => void refreshDatasets()} />
      )}
    </section>
  );
}
