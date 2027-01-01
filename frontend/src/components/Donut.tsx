// Parts of a total as a ring, with every part named beside it, so colour never carries it alone.
import { money, percent, segmentName } from "./format";
import type { Segment } from "../api/types";

const COLORS = ["#22398f", "#3b5bd0", "#7d95e6", "#b4c2f2"];
const OTHER = "#c9cedb";
const NAMED = COLORS.length;

/** The largest parts by name and the rest as "Other"; null when a ring cannot show the values. */
export function donutParts(segments: Segment[]) {
  const all = segments.map((s) => ({ name: s.segment, value: Number(s.value ?? 0) }));
  const total = all.reduce((sum, s) => sum + s.value, 0);
  if (total <= 0 || all.some((s) => s.value < 0)) return null;
  const ordered = all.sort((a, b) => b.value - a.value);
  const cut = ordered.length > NAMED + 1 ? NAMED : ordered.length;
  const rest = ordered.slice(cut);
  const parts = ordered.slice(0, cut);
  if (rest.length) {
    parts.push({ name: `Other (${rest.length})`, value: rest.reduce((sum, s) => sum + s.value, 0) });
  }
  return parts.map((p, i) => ({ ...p, share: p.value / total, color: COLORS[i] ?? OTHER }));
}

export function Donut({ parts, dimension, currency }: {
  parts: NonNullable<ReturnType<typeof donutParts>>; dimension: string; currency: string;
}) {
  let offset = 0;
  return (
    <div className="donut">
      <svg viewBox="0 0 120 120" aria-hidden="true">
        {parts.map((p) => {
          const length = p.share * 100;
          const gap = parts.length > 1 ? Math.min(0.8, length / 2) : 0;
          const start = offset;
          offset += length;
          return (
            <circle key={p.name} cx="60" cy="60" r="46" fill="none" stroke={p.color} strokeWidth="20"
                    pathLength={100} strokeDasharray={`${length - gap} ${100 - length + gap}`}
                    strokeDashoffset={-start} transform="rotate(-90 60 60)">
              <title>{`${segmentName(p.name, dimension)}: ${money(p.value, currency)} (${percent(p.share)})`}</title>
            </circle>
          );
        })}
      </svg>
      <ul>
        {parts.map((p) => (
          <li key={p.name}>
            <i style={{ background: p.color }} />
            <span>{segmentName(p.name, dimension)}<small>{money(p.value, currency)}</small></span>
            <strong>{percent(p.share)}</strong>
          </li>
        ))}
      </ul>
    </div>
  );
}
