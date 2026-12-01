// Pure helpers of the Settings and Import screens (tested in settings-logic.test.mjs).

import type { AccountLite, ImportReport, PreviewStatement, StatementPreview } from "@/lib/settings-api";

/** Validation mirrors the API (payday 1 to 31, plan a plain amount); an empty value clears it. */
export function planningErrors(payday: string, plan: string): { payday: string | null; plan: string | null } {
  const p = payday.trim();
  const m = plan.trim();
  return {
    payday: p && !(/^\d{1,2}$/.test(p) && Number(p) >= 1 && Number(p) <= 31) ? "Enter a day from 1 to 31, or leave it empty." : null,
    plan: m && !(/^\d+([.,]\d{1,2})?$/.test(m) && Number(m.replace(",", ".")) > 0) ? "Enter an amount such as 3200 or 3200.50, or leave it empty." : null,
  };
}

/** Accounts that can pay a card bill: everything except cards and broker accounts. */
export function payerAccounts(accounts: AccountLite[]): AccountLite[] {
  return accounts.filter((a) => !["credit_card", "card", "brokerage", "broker"].includes(a.type));
}

export const ACCEPTED_EXTENSIONS = [".csv", ".tsv", ".xml", ".pdf"] as const;
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

/** Why a file cannot be imported, or null when it can. */
export function fileProblem(name: string, size: number): string | null {
  const lower = name.toLowerCase();
  if (!ACCEPTED_EXTENSIONS.some((e) => lower.endsWith(e))) return "This file type is not supported. Use CSV, XML (camt.053) or PDF.";
  if (size > MAX_UPLOAD_BYTES) return "The file is larger than 20 MB.";
  if (size === 0) return "The file is empty.";
  return null;
}

export interface ImportTotals {
  added: number;
  merged: number;
  duplicates: number;
  review: number;
  failed: number;
  read: number;
}

/** Counts across all statements of a finished import. "To review" counts the statements' flagged
 *  lines when the API reports them, else the number of statements that need a look. */
export function reportTotals(report: ImportReport): ImportTotals {
  const t: ImportTotals = { added: 0, merged: 0, duplicates: 0, review: 0, failed: 0, read: 0 };
  for (const s of report.statements) {
    t.added += s.rows_inserted;
    t.merged += s.rows_merged;
    t.duplicates += s.rows_duplicate;
    t.failed += s.rows_failed;
    t.read += s.rows_total;
    if (s.needs_review) t.review += Math.max(1, s.review_reasons.length);
  }
  return t;
}

export interface PreviewTotals {
  add: number;
  merge: number;
  skip: number;
  review: number;
  read: number;
  refused: PreviewStatement[];
}

export function previewTotals(preview: StatementPreview): PreviewTotals {
  const t: PreviewTotals = { add: 0, merge: 0, skip: 0, review: 0, read: 0, refused: [] };
  for (const s of preview.statements) {
    if (!s.ok) {
      t.refused.push(s);
      continue;
    }
    t.add += s.would_add;
    t.merge += s.would_merge_into_pending;
    t.skip += s.would_skip_duplicate;
    t.review += s.would_flag_for_review;
    t.read += s.rows_total;
  }
  return t;
}

/** Balanced, mismatch or gap as a short word for the balance check, or null when not checkable. */
export function reconciliationWord(r: string): { status: "on-track" | "close" | "over"; label: string } | null {
  if (r === "balanced") return { status: "on-track", label: "Balanced" };
  if (r === "mismatch") return { status: "over", label: "Does not match" };
  if (r === "gap") return { status: "close", label: "Gap" };
  return null;
}

/** First failing statement message of a report, if every statement failed. */
export function reportFailure(report: ImportReport): string | null {
  if (report.statements.length === 0) return null;
  if (!report.statements.every((s) => s.status === "failed")) return null;
  return report.statements[0].error ?? "The file could not be imported.";
}

/** "Chrome on Android" from a user agent string; "Unknown device" when nothing matches. */
export function deviceName(ua: string | null | undefined): string {
  if (!ua) return "Unknown device";
  const os = /Android/i.test(ua) ? "Android"
    : /iPhone|iPad|iOS/i.test(ua) ? "iOS"
    : /Windows/i.test(ua) ? "Windows"
    : /Mac OS X|Macintosh/i.test(ua) ? "macOS"
    : /Linux/i.test(ua) ? "Linux"
    : null;
  const browser = /Edg\//i.test(ua) ? "Edge"
    : /OPR\/|Opera/i.test(ua) ? "Opera"
    : /Firefox\//i.test(ua) ? "Firefox"
    : /Chrome\/|CriOS/i.test(ua) ? "Chrome"
    : /Safari\//i.test(ua) ? "Safari"
    : null;
  if (browser && os) return `${browser} on ${os}`;
  return browser ?? os ?? "Unknown device";
}

/** Sessions other than this one, which "Sign out other devices" ends. */
export function otherSessions<T extends { current: boolean }>(sessions: T[]): T[] {
  return sessions.filter((s) => !s.current);
}

// ---- Password change and recovery codes ----

export const MISMATCH = "The two entries do not match.";
export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 1024;
export const PASSWORD_MIN_DISTINCT = 5;

/** The new-password rules of the API (length, distinct characters, not the e-mail) plus the form's
 *  own checks (differs from the current one, both entries match). Null when the form can be sent. */
export function passwordProblem(input: { email: string; current: string; next: string; confirm: string }): string | null {
  const { email, current, next, confirm } = input;
  if (next.length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters.`;
  if (next.length > PASSWORD_MAX) return `Use at most ${PASSWORD_MAX} characters.`;
  if (new Set(next).size < PASSWORD_MIN_DISTINCT) return `Use at least ${PASSWORD_MIN_DISTINCT} different characters.`;
  const mail = email.trim().toLowerCase();
  if (mail && (next.toLowerCase() === mail || next.toLowerCase() === mail.split("@")[0])) return "The password must not be your e-mail address.";
  if (next === current) return "The new password must differ from the current one.";
  if (next !== confirm) return MISMATCH;
  return null;
}

/** The text of the recovery-codes file: one code per line under a short note. */
export function recoveryCodesText(codes: string[], when: Date = new Date()): string {
  const day = when.toISOString().slice(0, 10);
  return [
    `Finpilot recovery codes (${day})`,
    "Each code works once to sign in when you cannot use your authenticator app.",
    "Keep this file somewhere safe and private.",
    "",
    ...codes,
    "",
  ].join("\n");
}

// ---- Several files in one go ----

export interface FileOutcome {
  name: string;
  /** imported: lines were added; already: the same file was imported before; failed: nothing was imported. */
  state: "imported" | "already" | "failed";
  lines: number;
  added: number;
  skipped: number;
  review: number;
  period: { start: string; end: string } | null;
  reconciliation: string;
  error: string | null;
}

/** Oldest file first when the names carry a date (the card bills do), so a chain of bills is checked in order. */
export function importOrder<T extends { name: string }>(files: T[]): T[] {
  return [...files].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
}

export function fileOutcome(name: string, report: ImportReport): FileOutcome {
  const failure = reportFailure(report);
  const t = reportTotals(report);
  const first = report.statements[0];
  return {
    name,
    state: failure ? "failed" : report.duplicate_file ? "already" : "imported",
    lines: t.read,
    added: t.added + t.merged,
    skipped: t.duplicates,
    review: t.review,
    period: first?.period_start && first.period_end ? { start: first.period_start, end: first.period_end } : null,
    reconciliation: first?.reconciliation ?? "not_applicable",
    error: failure,
  };
}

export function failedOutcome(name: string, message: string): FileOutcome {
  return { name, state: "failed", lines: 0, added: 0, skipped: 0, review: 0, period: null, reconciliation: "not_applicable", error: message };
}

export interface BatchTotals {
  files: number;
  imported: number;
  already: number;
  failed: number;
  added: number;
  review: number;
}

export function batchTotals(outcomes: FileOutcome[]): BatchTotals {
  const t: BatchTotals = { files: outcomes.length, imported: 0, already: 0, failed: 0, added: 0, review: 0 };
  for (const o of outcomes) {
    t[o.state] += 1;
    t.added += o.added;
    t.review += o.review;
  }
  return t;
}
