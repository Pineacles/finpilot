// Formatting helpers (docs/design/DESIGN.md section 8). Everything goes through Intl, never
// hand-built. This file stays free of non-erasable TypeScript syntax and extensionless
// imports so `node --test` can run src/lib/format.test.mjs against it directly.

export const ZONE = "Europe/Zurich";
const MINUS = "−";
const NBSP = " ";

const nf = new Intl.NumberFormat("de-CH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const nfInt = new Intl.NumberFormat("de-CH", { maximumFractionDigits: 0 });
const pctFmt = new Intl.NumberFormat("de-CH", {
  style: "percent",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
  signDisplay: "exceptZero",
});
const dayMonthFmt = new Intl.DateTimeFormat("de-CH", { day: "2-digit", month: "2-digit", timeZone: ZONE });
const fullDateFmt = new Intl.DateTimeFormat("de-CH", { dateStyle: "medium", timeZone: ZONE });
const dayMonthYearFmt = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: ZONE });
const longDayFmt = new Intl.DateTimeFormat("en-CH", { weekday: "long", day: "numeric", month: "long", timeZone: ZONE });
const timeFmt = new Intl.DateTimeFormat("de-CH", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: ZONE });
const ymdFmt = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: ZONE });

/** ASCII hyphen-minus and any U+2212 already produced by ICU become the typographic minus. */
function withMinus(s: string): string {
  return s.replace(/-/g, MINUS);
}

/** A value that rounds to zero at the given digits is zero, not "-0.00". */
function zeroed(v: number, digits: number): number {
  return Math.abs(v) < 0.5 * 10 ** -digits ? 0 : v;
}

/** 1'234.50 and −64.35 (U+2212). */
export function amount(v: number): string {
  return withMinus(nf.format(zeroed(v, 2)));
}

/** Money in gets a leading plus: +45.00. Money out keeps the minus. */
export function signed(v: number): string {
  const z = zeroed(v, 2);
  return (z > 0 ? "+" : "") + amount(z);
}

/** Chart ticks and totals without decimals: 75'000. */
export function amountInt(v: number): string {
  return withMinus(nfInt.format(zeroed(v, 0)));
}

/** Percent change from a FRACTION: 0.0147 becomes +1.47%, -0.02 becomes −2.00%. */
export function pct(fraction: number): string {
  return withMinus(pctFmt.format(zeroed(fraction, 4)));
}

/** Same as pct for a value already in percent points: 1.47 becomes +1.47%. */
export function pctPoints(points: number): string {
  return pct(points / 100);
}

/** In running prose CHF and the number are joined with a non-breaking space. */
export function prose(v: number, currency = "CHF"): string {
  return `${currency}${NBSP}${amount(v)}`;
}

export interface MoneyParts {
  /** "" | "+" | MINUS */
  sign: string;
  /** Number without sign: 1'234.50 */
  digits: string;
  /** Currency code, or null in rows and tables where the column says it once. */
  currency: string | null;
}

/**
 * Splits a figure so the UI can set CHF as its own raised span (figures) or leave it out
 * (rows and tables). `showPlus` adds + for money in.
 */
export function moneyParts(v: number, opts: { currency?: string | false; showPlus?: boolean } = {}): MoneyParts {
  const z = zeroed(v, 2);
  const digits = nf.format(Math.abs(z));
  let sign = "";
  if (z < 0) sign = MINUS;
  else if (z > 0 && opts.showPlus) sign = "+";
  const currency = opts.currency === false ? null : (opts.currency ?? "CHF");
  return { sign, digits, currency };
}

/** 12.11. */
export function dayMonth(d: Date | string): string {
  return dayMonthFmt.format(toDate(d));
}

/** 12.11.2026 */
export function fullDate(d: Date | string): string {
  return fullDateFmt.format(toDate(d));
}

/** 3 Dec 2024 */
export function dayMonthYear(d: Date | string): string {
  return dayMonthYearFmt.format(toDate(d));
}

/** Thursday, 12 November */
export function longDay(d: Date | string): string {
  return longDayFmt.format(toDate(d));
}

/** 24 hour time: 12:41 */
export function time(d: Date | string): string {
  return timeFmt.format(toDate(d));
}

// A bare YYYY-MM-DD is a calendar day, not an instant: keep its own day instead of letting a
// UTC midnight slide to another day in Zurich.
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

function toDate(d: Date | string): Date {
  if (d instanceof Date) return d;
  if (DATE_ONLY.test(d)) return new Date(`${d}T12:00:00Z`);
  return new Date(d);
}

/** The Zurich calendar day of an instant or a bare date, as YYYY-MM-DD. */
export function zurichDay(d: Date | string): string {
  return ymdFmt.format(toDate(d));
}

/** Whole calendar days from `from` to `to` in Zurich (positive when `to` is later). */
export function dayDiff(from: Date | string, to: Date | string): number {
  const [fy, fm, fd] = zurichDay(from).split("-").map(Number);
  const [ty, tm, td] = zurichDay(to).split("-").map(Number);
  return Math.round((Date.UTC(ty, tm - 1, td) - Date.UTC(fy, fm - 1, fd)) / 86_400_000);
}

/** List dates: Today, Yesterday, 12.11. within the current year, 12.11.2025 otherwise. */
export function listDate(d: Date | string, now: Date = new Date()): string {
  const ago = dayDiff(d, now);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  const sameYear = zurichDay(d).slice(0, 4) === zurichDay(now).slice(0, 4);
  return sameYear ? dayMonth(d) : fullDate(d);
}

/** Group headers in lists: Today, Yesterday, then Thursday, 12 November (plus the year in another year). */
export function dayHeader(d: Date | string, now: Date = new Date()): string {
  const ago = dayDiff(d, now);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  const sameYear = zurichDay(d).slice(0, 4) === zurichDay(now).slice(0, 4);
  return sameYear ? longDay(d) : `${longDay(d)} ${zurichDay(d).slice(0, 4)}`;
}

// ---- Older helpers, kept for the screens that are not redesigned yet --------------------------

/** "CHF 1'234.50" with the typographic minus. Prefer Money or prose() in new code. */
export function formatCurrency(value: number, currency = "CHF"): string {
  return withMinus(new Intl.NumberFormat("de-CH", { style: "currency", currency }).format(value));
}

/** +1.47% from percent points (not a fraction). */
export function formatPct(value: number): string {
  return pctPoints(value);
}

export function formatDate(dateStr: string): string {
  return fullDate(dateStr);
}

export function cn(...classes: (string | false | undefined | null)[]): string {
  return classes.filter(Boolean).join(" ");
}

/** "prices as of X": relative time for a nullable ISO timestamp. Returns
 * "unknown" rather than silently showing nothing when we have no timestamp
 * at all (e.g. a price that has never successfully been fetched). */
export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "unknown";
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return "unknown";
  const diffMs = Date.now() - then;
  const diffSec = Math.round(diffMs / 1000);
  if (diffSec < 5) return "just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.round(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.round(diffHr / 24);
  return `${diffDay}d ago`;
}
