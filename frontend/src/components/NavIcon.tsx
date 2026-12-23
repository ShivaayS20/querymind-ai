// One line icon per module, drawn on a 16px grid in the current text colour.
const PATHS: Record<string, string> = {
  dashboard: "M2 2h5v5H2zM9 2h5v5H9zM2 9h5v5H2zM9 9h5v5H9z",
  datasets: "M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2zM2 4v8c0 1.1 2.7 2 6 2s6-.9 6-2V4M2 8c0 1.1 2.7 2 6 2s6-.9 6-2",
  analyst: "M2 3h12v8H7l-3 3v-3H2zM5 6h6M5 8.5h4",
  rca: "M8 2v4M8 6H3v4M8 6h5v4M8 6v4M1.5 10h3v4h-3zM6.5 10h3v4h-3zM11.5 10h3v4h-3z",
  predictive: "M2 2v12h12M4.5 10.5l3-3.5 2.5 2 4-5",
  audit: "M3 2h10v12H3zM5.5 8l1.8 1.8L10.8 6",
};

export function NavIcon({ name }: { name: string }) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.3"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
