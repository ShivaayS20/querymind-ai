// One line icon per module and dashboard figure, drawn on a 16px grid in the current text colour.
const PATHS: Record<string, string> = {
  dashboard: "M2 2h5v5H2zM9 2h5v5H9zM2 9h5v5H2zM9 9h5v5H9z",
  datasets: "M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2zM2 4v8c0 1.1 2.7 2 6 2s6-.9 6-2V4M2 8c0 1.1 2.7 2 6 2s6-.9 6-2",
  analyst: "M2 3h12v8H7l-3 3v-3H2zM5 6h6M5 8.5h4",
  rca: "M8 2v4M8 6H3v4M8 6h5v4M8 6v4M1.5 10h3v4h-3zM6.5 10h3v4h-3zM11.5 10h3v4h-3z",
  predictive: "M2 2v12h12M4.5 10.5l3-3.5 2.5 2 4-5",
  audit: "M3 2h10v12H3zM5.5 8l1.8 1.8L10.8 6",
  revenue: "M1.5 4h13v8h-13zM8 6.2a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6M4 8h.01M12 8h.01",
  order_volume: "M3 5h10l1 9H2zM5.5 7V4a2.5 2.5 0 0 1 5 0v3",
  aov: "M3 1.5h10v13l-2-1.3-1.5 1.3L8 13.2l-1.5 1.3L5 13.2l-2 1.3zM5.5 5h5M5.5 8h5",
  error: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6M8 8h.01",
  baseline: "M2 14h12M4 14V9M8 14V5M12 14V7",
  result: "M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2M5.3 8.2l1.9 1.9 3.6-4",
  calendar: "M2.5 3.5h11v10h-11zM2.5 6.5h11M5.5 2v3M10.5 2v3",
  anomaly: "M8 2l6.5 12h-13zM8 6.5v3.5M8 12h.01",
};

export function NavIcon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
