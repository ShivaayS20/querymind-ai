// Display formatting only. Values come from the API; nothing here computes a metric.

// How the selected dataset writes amounts and regions; App sets it when the dataset changes.
// Olist regions are IBGE codes, an uploaded sales file has its own names.
const current = { currency: "BRL", codedRegions: true };
export function setDatasetFormat(format: typeof current): void {
  Object.assign(current, format);
}

const SYMBOLS: Record<string, string> = { BRL: "R$", INR: "₹", USD: "$", EUR: "€", GBP: "£" };

export function money(value: number | null | undefined, currency = current.currency): string {
  if (value === null || value === undefined) return "not available";
  const sign = value < 0 ? "-" : "";
  return `${sign}${currencySymbol(currency)} ${Math.abs(value).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function percent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "not available";
  return `${(value * 100).toFixed(digits)}%`;
}

export function count(value: number | null | undefined): string {
  if (value === null || value === undefined) return "not available";
  return Math.round(value).toLocaleString("en-US");
}

export function byUnit(value: number | null | undefined, unit: string, currency = current.currency): string {
  if (unit === "currency") return money(value, currency);
  if (unit === "ratio") return percent(value);
  if (unit === "count") return count(value);
  if (value === null || value === undefined) return "not available";
  return value.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

export function periodText(p: { start: string; end: string } | null | undefined): string {
  return p ? rangeText(p.start, p.end) : "";
}

export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined) return "–";
  return value < 1000 ? `${Math.round(value)} ms` : `${(value / 1000).toFixed(1)} s`;
}

export function dateTime(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : "–";
}

/** The last day of the month that starts on `monthStart` (YYYY-MM-DD). */
export function monthEnd(monthStart: string): string {
  const [y, m] = monthStart.split("-").map(Number) as [number, number];
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return `${monthStart.slice(0, 7)}-${String(last).padStart(2, "0")}`;
}

/** The latest complete months (at most six) whose preceding period of the same length is also in the
 *  data, so the dashboard opens on a fair comparison. All of the latest six if there is none. */
export function comparablePeriod(months: string[], coverageStart: string | null): [string, string] | null {
  const last = months[months.length - 1];
  if (!last) return null;
  const end = monthEnd(last);
  const recent = months.slice(-6);
  const dataStart = Date.parse(`${(coverageStart ?? months[0]!).slice(0, 7)}-01`);
  const day = 86_400_000;
  const fair = recent.find((start) => {
    const length = Date.parse(end) - Date.parse(start) + day;
    return Date.parse(start) - length >= dataStart;
  });
  return [fair ?? recent[0]!, end];
}

/** The first day of the month before `monthStart`. */
export function previousMonth(monthStart: string): string {
  const [y, m] = monthStart.split("-").map(Number) as [number, number];
  const d = new Date(Date.UTC(y, m - 2, 1));
  return d.toISOString().slice(0, 10);
}

export function currencySymbol(currency = current.currency): string {
  return SYMBOLS[currency] ?? currency;
}

/** The chart axis for amounts, such as "R$ 200k". */
export function moneyAxis(currency = current.currency) {
  return { tickprefix: `${currencySymbol(currency)} `, tickformat: "~s" };
}

const REGIONS: Record<string, string> = {
  N: "North", NE: "Northeast", CO: "Central-West", SE: "Southeast", S: "South",
};

/** A segment as people write it: "watches_gifts" → "Watches gifts", region "NE" → "Northeast (NE)". */
export function segmentName(segment: string, dimension?: string): string {
  if (dimension === "region" && current.codedRegions && REGIONS[segment]) return `${REGIONS[segment]} (${segment})`;
  if (segment === "product_id") return "Product";
  const text = segment.replaceAll("_", " ");
  return /^[a-z]/.test(text) ? text.charAt(0).toUpperCase() + text.slice(1) : text;
}

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                "October", "November", "December"];
const monthName = (ym: string) => `${MONTHS[Number(ym.slice(5, 7)) - 1]} ${ym.slice(0, 4)}`;
const dayName = (d: string) => `${Number(d.slice(8, 10))} ${monthName(d).slice(0, 3)} ${d.slice(0, 4)}`;

/** "August 2018" for a whole month, "2017" for a whole year, otherwise both dates. */
export function rangeText(start: string, end: string): string {
  if (start.endsWith("-01-01") && end === `${start.slice(0, 4)}-12-31`) return start.slice(0, 4);
  if (start.endsWith("-01") && end === monthEnd(start)) return monthName(start);
  return `${dayName(start)} to ${dayName(end)}`;
}

/** Answer text for reading: ISO periods become month names and snake_case names become words.
 *  Amounts and percentages are never touched. */
export function readable(text: string): string {
  const day = "\\d{4}-(?:0[1-9]|1[0-2])-\\d{2}";
  return text
    .replace(new RegExp(`(${day}) (?:to|through|until) (${day})`, "g"), (_, a: string, b: string) => rangeText(a, b))
    .replace(new RegExp(`\\b${day}\\b`, "g"), dayName)
    .replace(/\b\d{4}-(?:0[1-9]|1[0-2])\b(?!-)/g, monthName)
    .replace(/\b[a-z]+(?:_[a-z0-9]+)+\b/g, (name) => name.replaceAll("_", " "));
}

/** A caveat in plain words; the API's capability wording is meant for developers. */
export function noteText(text: string): string {
  return readable(text).replace(
    /: (\w+) data is (unknown|none) in this dataset \(needs [^)]*\)/g,
    (_, what: string, state: string) =>
      state === "unknown" ? ` because this dataset does not record ${what}` : ` because this dataset has no ${what} data`,
  );
}

/** The first sentence, and the rest. */
export function splitSummary(text: string): [string, string] {
  const at = text.search(/[.!?]\s+(?=[A-Z])/);
  return at < 0 ? [text, ""] : [text.slice(0, at + 1), text.slice(at + 1).trim()];
}
