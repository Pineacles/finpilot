// "From the bank": the text and fields the bank sent, shown as they came (DESIGN.md meta and mono styles).
// Pure and erasable TypeScript, so node --test can run bank.test.mjs.

import { fullDate } from "./format.ts";
import { sourceName } from "./provenance.ts";
import type { TransactionDetail } from "./types.ts";

/** IBAN in groups of four: CH93 0076 2011 6238 5295 7. */
export function groupIban(iban: string): string {
  return iban.replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim();
}

export interface BankRow { label: string; value: string; mono?: boolean }

const has = (v: string | null | undefined): v is string => typeof v === "string" && v.trim() !== "";

/** The rows of the section, only those with a value. The full description is separate (it keeps its line breaks). */
export function bankRows(d: TransactionDetail): BankRow[] {
  const b = d.bank;
  const rows: BankRow[] = [];
  if (!b) return rows;
  if (has(b.merchant_raw)) rows.push({ label: "Merchant text", value: b.merchant_raw, mono: true });
  if (has(b.counterparty_name)) rows.push({ label: "Counterparty", value: b.counterparty_name });
  if (has(b.counterparty_iban)) rows.push({ label: "Counterparty IBAN", value: groupIban(b.counterparty_iban), mono: true });
  rows.push({ label: "Purchase date", value: fullDate(d.date) });
  if (b.booking_date) rows.push({ label: "Booked", value: fullDate(b.booking_date) });
  if (b.value_date) rows.push({ label: "Value date", value: fullDate(b.value_date) });
  if (d.original_amount !== null && d.original_amount !== undefined && has(d.original_currency)) {
    rows.push({ label: "Original amount", value: `${d.original_currency} ${d.original_amount.toLocaleString("de-CH", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` });
    const rate = d.provenance?.fx_rate;
    if (rate) rows.push({ label: "Rate", value: String(rate) });
  }
  const ref = d.external_ref ?? d.provenance?.external_ref;
  if (has(ref)) rows.push({ label: "Bank reference", value: ref, mono: true });
  const p = d.provenance;
  if (p) {
    const from = p.import_batch ? sourceName(p.import_batch.connector) : sourceName(p.source);
    rows.push({ label: "Source", value: b.imported_at && p.import_batch ? `${from} import of ${fullDate(b.imported_at)}` : from });
  }
  return rows;
}

/** A pattern to teach from the raw text: the merchant text (or the first line of the description), lower case,
 *  digit runs and punctuation dropped, at most four words. Finpilot matches patterns as lower-case substrings. */
export function patternFromRaw(b: { merchant_raw?: string | null; description?: string | null; counterparty_name?: string | null } | null | undefined): string {
  if (!b) return "";
  const source = [b.merchant_raw, b.counterparty_name, (b.description ?? "").split("\n")[0]].find(has) ?? "";
  const words = source.toLowerCase().replace(/[0-9*#]+/g, " ").split(/[^\p{L}]+/u).filter((w) => w.length > 1);
  return words.slice(0, 4).join(" ");
}

/** The second, muted line of a list row: the bank's own text when it differs from the cleaned name. */
export function rawLine(t: { merchant: string; merchant_raw?: string | null; description?: string | null }): string {
  const text = (has(t.merchant_raw) ? t.merchant_raw : (t.description ?? "").split("\n")[0]).replace(/\s+/g, " ").trim();
  return text && text.toLowerCase() !== t.merchant.trim().toLowerCase() ? text : "";
}
