// Upload one sales file of any layout: match its columns, check the totals, then import.
import { type FormEvent, useRef, useState } from "react";
import { api } from "../api/client";
import type { ImportMapping, SalesPreview } from "../api/types";
import { count, money, rangeText, segmentName } from "./format";
import { Caveats, ErrorBox, Loading } from "./Status";
import { Card, Stat, Stats } from "./ui";
import { errorText } from "./useAsync";

const CURRENCIES: [string, string][] = [
  ["INR", "₹ Indian rupee"], ["USD", "$ US dollar"], ["EUR", "€ Euro"], ["GBP", "£ British pound"],
  ["BRL", "R$ Brazilian real"], ["AED", "UAE dirham"], ["AUD", "Australian dollar"],
  ["CAD", "Canadian dollar"], ["SGD", "Singapore dollar"],
];

const FIELDS: { name: string; label: string; hint: string }[] = [
  { name: "order_date", label: "Sale date", hint: "Required" },
  { name: "line_total", label: "Sales amount", hint: "The row's total. Or use the unit price and quantity." },
  { name: "unit_price", label: "Unit price", hint: "Used with the quantity when there is no sales amount" },
  { name: "quantity", label: "Quantity", hint: "Counts as 1 when not selected" },
  { name: "order_id", label: "Order or bill number", hint: "Groups rows into one order" },
  { name: "product", label: "Product", hint: "For questions about products" },
  { name: "category", label: "Category", hint: "What the dashboard groups sales by" },
  { name: "region", label: "Region, branch or city", hint: "For sales by place" },
  { name: "state", label: "State", hint: "A second level of place" },
  { name: "customer", label: "Customer", hint: "For new and returning customers. Stored as a code, not the name." },
  { name: "status", label: "Order status", hint: "Cancelled orders are left out of sales" },
  { name: "discount", label: "Discount amount", hint: "Only if the sales amount is before discount" },
  { name: "refund", label: "Refund amount", hint: "Subtracted from sales" },
  { name: "shipping", label: "Delivery charge", hint: "Reported separately from sales" },
];

const PROBLEMS: Record<string, string> = {
  exact_duplicate: "Repeated rows with the same bill number",
  summary_row: "Total rows",
  missing_date: "Rows without a date",
  invalid_date: "Dates that cannot be read",
  missing_amount: "Rows without an amount",
  invalid_amount: "Amounts that cannot be read",
  invalid_quantity: "Quantities that cannot be read",
  return_row: "Returns (negative amount or quantity)",
};

function PreviewCheck({ preview, currency }: { preview: SalesPreview; currency: string }) {
  const c = preview.check;
  if (!c) return <Caveats items={preview.mapping_problems.map((p) => `To continue, ${p}.`)} />;
  return (
    <div className="stack">
      <Stats>
        <Stat label="Total sales" highlight note="compare this with your own figure"
              value={currency ? money(c.sales, currency) : c.sales.toLocaleString("en-US", { minimumFractionDigits: 2 })} />
        <Stat label="Orders" value={count(c.orders)}
              note={c.cancelled_orders ? `${count(c.cancelled_orders)} cancelled, not counted` : undefined} />
        <Stat label="Rows to load" value={count(c.usable_rows)} note={`of ${count(c.rows)} in the file`} />
        <Stat label="Period" value={c.first_date && c.last_date ? rangeText(c.first_date, c.last_date) : "–"} />
      </Stats>
      <ErrorBox message={c.blocking} />
      <Caveats items={c.warnings} />
      {c.problems.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Not loaded</th><th className="num">Rows</th><th>Examples</th></tr></thead>
            <tbody>
              {c.problems.map((p) => (
                <tr key={p.problem}>
                  <td>{PROBLEMS[p.problem] ?? segmentName(p.problem)}</td>
                  <td className="num">{count(p.rows)}</td>
                  <td className="muted">
                    {p.examples.map((e) => `row ${e.row}${e.value ? ` (${e.value})` : ""}`).join(", ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function SalesUpload({ onUploaded }: { onUploaded: (id: number) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [currency, setCurrency] = useState("");
  const [preview, setPreview] = useState<SalesPreview | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const latest = useRef(0); // only the newest preview may update the page

  async function check(target: File, change: { mapping?: ImportMapping; sheet?: string } = {}) {
    const turn = ++latest.current;
    const form = new FormData();
    form.append("file", target);
    if (change.mapping) form.append("mapping", JSON.stringify(change.mapping));
    if (change.sheet) form.append("sheet", change.sheet);
    setBusy(change.mapping ? "Checking" : "Reading the file");
    setError(null);
    try {
      const result = await api.previewSales(form);
      if (turn !== latest.current) return;
      setPreview(result);
      if (!change.mapping) {
        setNotes(result.notes);
        setCurrency((c) => result.currency ?? c);
      }
    } catch (err) {
      if (turn === latest.current) setError(errorText(err));
    } finally {
      if (turn === latest.current) setBusy(null);
    }
  }

  function choose(chosen: File | null) {
    latest.current += 1;
    setFile(chosen);
    setPreview(null);
    setNotes([]);
    setCurrency("");
    setError(null);
    setBusy(null);
    if (!chosen) return;
    setName(chosen.name.replace(/\.[^.]+$/, ""));
    void check(chosen);
  }

  function update(mapping: ImportMapping) {
    if (!file || !preview) return;
    setPreview({ ...preview, mapping });
    void check(file, { mapping });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || !preview) return;
    const form = new FormData();
    form.append("name", name);
    form.append("profile", "sales_v1");
    form.append("currency", currency);
    form.append("mapping", JSON.stringify(preview.mapping));
    form.append("files", file);
    setBusy("Importing");
    setError(null);
    try {
      const { dataset_id } = await api.upload(form);
      choose(null);
      onUploaded(dataset_id);
    } catch (err) {
      setError(errorText(err));
      setBusy(null);
    }
  }

  const m = preview?.mapping;
  const samples = new Map(preview?.columns.map((c) => [c.name, c.samples]));
  const canImport = Boolean(preview?.check && !preview.check.blocking && !busy && !error && name.trim() && currency);
  return (
    <Card title="Upload your sales file" note="Excel (.xlsx) or CSV, one row per sale or per item sold">
      <form className="stack" onSubmit={submit}>
        {!file ? (
          <label>
            Sales file
            <input type="file" accept=".csv,.xlsx" onChange={(e) => choose(e.target.files?.[0] ?? null)} />
          </label>
        ) : (
          <p>{file.name} <button type="button" className="link" onClick={() => choose(null)}>Choose another file</button></p>
        )}
        {preview && m && (
          <>
            <div className="actions">
              <label>Name <input value={name} onChange={(e) => setName(e.target.value)} required /></label>
              <label>
                Currency
                <select value={currency} onChange={(e) => setCurrency(e.target.value)} required>
                  <option value="">Choose…</option>
                  {CURRENCIES.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
                </select>
              </label>
              <label>
                Date order
                <select value={m.date_order}
                        onChange={(e) => update({ ...m, date_order: e.target.value as "dmy" | "mdy" })}>
                  <option value="dmy">Day / month / year</option>
                  <option value="mdy">Month / day / year</option>
                </select>
              </label>
              {preview.sheets.length > 1 && (
                <label>
                  Sheet
                  <select value={m.sheet ?? ""} onChange={(e) => file && void check(file, { sheet: e.target.value })}>
                    {preview.sheets.map((s) => <option key={s}>{s}</option>)}
                  </select>
                </label>
              )}
            </div>
            <Caveats items={notes} />
            <div className="table-wrap">
              <table>
                <thead><tr><th>We need</th><th>Column in your file</th><th>First values</th></tr></thead>
                <tbody>
                  {FIELDS.map((f) => (
                    <tr key={f.name}>
                      <td>{f.label}<div className="muted small">{f.hint}</div></td>
                      <td>
                        <select aria-label={f.label} value={m.columns[f.name] ?? ""}
                                onChange={(e) => {
                                  const { [f.name]: _, ...columns } = m.columns;
                                  if (e.target.value) columns[f.name] = e.target.value;
                                  update({ ...m, columns });
                                }}>
                          <option value="">Not in my file</option>
                          {preview.columns.map((c) => <option key={c.name}>{c.name}</option>)}
                        </select>
                      </td>
                      <td className="muted">{(samples.get(m.columns[f.name] ?? "") ?? []).map((v) => v.replace(" 00:00:00", "")).join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <PreviewCheck preview={preview} currency={currency} />
          </>
        )}
        {busy && <Loading what={busy} />}
        <ErrorBox message={error} />
        {preview && (
          <div className="actions">
            <button type="submit" disabled={!canImport}>Import</button>
            {!currency && <span className="muted small">Choose the currency to import.</span>}
          </div>
        )}
        <p className="muted small">
          Questions on the AI Analyst page send totals and names of products, categories and places to the
          AI provider. The file itself, customer names and bill numbers are not sent.
        </p>
      </form>
    </Card>
  );
}
