// The small set of layout pieces every page is built from.
import { type ReactNode, useEffect, useState } from "react";
import { NavIcon } from "./NavIcon";
import { percent } from "./format";

export function PageHeader({ title, description, children }: {
  title: string; description: string; children?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {children && <div className="actions">{children}</div>}
    </header>
  );
}

export function Card({ title, note, children }: { title?: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="card">
      {title && (
        <div className="card-head">
          <h2>{title}</h2>
          {note && <span className="muted small">{note}</span>}
        </div>
      )}
      <div className="card-body">{children}</div>
    </section>
  );
}

/** A formatted value; missing data gets its own look so it is never read as zero. */
export function Value({ text }: { text: string }) {
  return text.toLowerCase() === "not available" ? <span className="na">Not available</span> : <>{text}</>;
}

export function Stats({ children }: { children: ReactNode }) {
  return <div className="stats">{children}</div>;
}

export function Stat({ label, value, note, highlight = false }: {
  label: string; value: string; note?: ReactNode; highlight?: boolean;
}) {
  return (
    <div className={highlight ? "stat key" : "stat"}>
      <div className="stat-label">{label}</div>
      <div className="stat-value"><Value text={value} /></div>
      {note && <div className="stat-note">{note}</div>}
    </div>
  );
}

/** A relative change of a figure that is better when higher: arrow, sign and colour. */
export function Delta({ value }: { value: number }) {
  return (
    <span className={`delta ${value === 0 ? "" : value > 0 ? "delta-good" : "delta-bad"}`}>
      {value === 0 ? "" : value > 0 ? "▲ +" : "▼ "}{percent(value)}
    </span>
  );
}

/** One headline figure as a card; `main` is the highlighted one. Wrap a row of them in `.kpis`. */
export function KpiCard({ icon, label, value, note, main = false }: {
  icon: string; label: string; value: string; note: ReactNode; main?: boolean;
}) {
  return (
    <div className={main ? "kpi main" : "kpi"}>
      <span className="kpi-icon"><NavIcon name={icon} size={20} /></span>
      <div className="stat-label">{label}</div>
      <div className="stat-value"><Value text={value} /></div>
      <div className="stat-note">{note}</div>
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="card empty">
      <strong>{title}</strong>
      {children}
    </div>
  );
}

/** A scrollable table; `num` names the columns that hold right-aligned numbers. */
export function Table({ columns, num = [], clickable = false, children }: {
  columns: string[]; num?: string[]; clickable?: boolean; children: ReactNode;
}) {
  return (
    <div className="table-wrap">
      <table className={clickable ? "clickable" : undefined}>
        <thead><tr>{columns.map((c) => <th key={c} className={num.includes(c) ? "num" : undefined}>{c}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export interface BarRow {
  key: string;
  cells: string[]; // the first cell is the row label, the rest are right-aligned values
  bar: number | null;
}

/** A table with an inline bar per row. Bars show the same number as the `barLabel` column;
 *  with both signs they diverge from a centre line, and decreases are always rust. */
export function BarTable({ columns, rows, barLabel, limit = 8 }: {
  columns: string[]; rows: BarRow[]; barLabel: string; limit?: number;
}) {
  const [all, setAll] = useState(false);
  const max = Math.max(...rows.map((r) => Math.abs(r.bar ?? 0)), 0);
  const diverging = rows.some((r) => (r.bar ?? 0) < 0) && rows.some((r) => (r.bar ?? 0) > 0);
  const shown = all ? rows : rows.slice(0, limit);
  const bar = (value: number | null) => {
    if (value === null || value === 0 || max === 0) return null;
    const width = (Math.abs(value) / max) * (diverging ? 50 : 100);
    const left = diverging ? (value < 0 ? 50 - width : 50) : 0;
    return <i className={value < 0 ? "neg" : ""} style={{ left: `${left}%`, width: `${width}%` }} />;
  };
  return (
    <>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {columns.map((c, i) => <th key={c} className={i ? "num" : ""}>{c}</th>)}
              <th className="bar-cell">{barLabel}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => (
              <tr key={r.key}>
                {r.cells.map((c, i) => <td key={i} className={i ? "num" : ""}><Value text={c} /></td>)}
                <td className="bar-cell">
                  <div className={diverging ? "bar diverging" : "bar"} aria-hidden="true">{bar(r.bar)}</div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > limit && (
        <p className="table-foot">
          Showing {shown.length} of {rows.length}.{" "}
          <button type="button" className="link" onClick={() => setAll(!all)}>
            {all ? "Show fewer" : "Show all"}
          </button>
        </p>
      )}
    </>
  );
}

export function Drawer({ title, onClose, children }: {
  title: string; onClose: () => void; children: ReactNode;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <aside className="drawer" role="dialog" aria-label={title}>
      <div className="drawer-head">
        <h2>{title}</h2>
        <button type="button" className="secondary" onClick={onClose}>Close</button>
      </div>
      <div className="drawer-body stack">{children}</div>
    </aside>
  );
}
