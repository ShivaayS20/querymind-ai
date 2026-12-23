import { noteText } from "./format";
import { Empty } from "./ui";

export function Loading({ what = "Loading" }: { what?: string }) {
  return <p className="muted" role="status">{what}…</p>;
}

export function ErrorBox({ message }: { message: string | null }) {
  return message ? <p className="error-box" role="alert">{message}</p> : null;
}

const LABELS: Record<string, string> = { ok: "OK", not_available: "Not available", partial_period: "Partial period" };

export function Badge({ value }: { value: string | null | undefined }) {
  const v = value ?? "–";
  const label = LABELS[v] ?? (v.charAt(0).toUpperCase() + v.slice(1)).replaceAll("_", " ");
  const missing = v === "not_available" || v === "unknown";
  return (
    <span className={missing ? "na" : `badge badge-${v.replace(/[^a-z_]/gi, "")}`}>{label}</span>
  );
}

export function Caveats({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <ul className="notes">
      {items.map((c) => (
        <li key={c}>{noteText(c)}</li>
      ))}
    </ul>
  );
}

export function NeedsDataset() {
  return (
    <Empty title="No dataset selected">
      Choose a ready dataset at the top of the page, or upload one on the Datasets page.
    </Empty>
  );
}
