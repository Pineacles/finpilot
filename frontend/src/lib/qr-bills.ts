// Swiss QR-bills: types and the pure helpers the screen uses (the calls are in qr-bills-api.ts).

export interface QrIssue { field: string; code: string; message: string; severity: "error" | "warning" }
export interface QrParty { name: string; address: string }
export interface ParsedBill {
  valid: boolean; issues: QrIssue[]; payload: string; iban: string; qr_iban: boolean;
  creditor: QrParty; debtor: QrParty | null; amount: number | null; currency: string;
  reference_type: "QRR" | "SCOR" | "NON" | string; reference: string; message: string; billing_info: string;
  already_saved_as: string | null;
}
export interface QrBill {
  id: string; creditor_name: string; creditor_address: string | null; iban: string; amount: number | null;
  currency: string; reference_type: string; reference: string | null; message: string | null;
  due_date: string | null; status: "open" | "paid"; paid_on: string | null;
}

/** IBAN in groups of four, as printed on a bill. */
export function formatIban(iban: string): string {
  return iban.replace(/\s+/g, "").replace(/(.{4})/g, "$1 ").trim();
}

/** A QR reference (27 digits) as printed: 2 then groups of 5. Other references in groups of 4. */
export function formatReference(type: string, ref: string): string {
  const clean = ref.replace(/\s+/g, "");
  if (type === "QRR" && /^\d{27}$/.test(clean)) {
    return [clean.slice(0, 2), ...[2, 7, 12, 17, 22].map((i) => clean.slice(i, i + 5))].join(" ");
  }
  return clean.replace(/(.{4})/g, "$1 ").trim();
}

export function referenceLabel(type: string): string {
  return type === "QRR" ? "QR reference" : type === "SCOR" ? "Creditor reference" : "No reference";
}

export const errorsOf = (b: ParsedBill): QrIssue[] => b.issues.filter((i) => i.severity === "error");
export const warningsOf = (b: ParsedBill): QrIssue[] => b.issues.filter((i) => i.severity === "warning");

/** A bill can be saved when it is valid and not saved already. */
export const canSave = (b: ParsedBill): boolean => b.valid && b.already_saved_as === null;

export type DueState = "overdue" | "soon" | "later" | "none";

/** Days are whole calendar days between `today` and `due` (both YYYY-MM-DD). */
export function dueState(due: string | null, today: string, soonDays = 7): DueState {
  if (!due) return "none";
  const days = Math.round((Date.parse(`${due}T12:00:00Z`) - Date.parse(`${today}T12:00:00Z`)) / 86_400_000);
  return days < 0 ? "overdue" : days <= soonDays ? "soon" : "later";
}

/** Open bills first (due soonest, no due date last), then paid ones, newest payment first. */
export function sortBills(bills: readonly QrBill[]): QrBill[] {
  const open = bills.filter((b) => b.status === "open").sort((a, b) => (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"));
  const paid = bills.filter((b) => b.status === "paid").sort((a, b) => (b.paid_on ?? "").localeCompare(a.paid_on ?? ""));
  return [...open, ...paid];
}

/** What the open bills with an amount add up to, per currency. */
export function openTotals(bills: readonly QrBill[]): { currency: string; total: number }[] {
  const per = new Map<string, number>();
  for (const b of bills) if (b.status === "open" && b.amount !== null) per.set(b.currency, (per.get(b.currency) ?? 0) + b.amount);
  return [...per].map(([currency, total]) => ({ currency, total: Math.round(total * 100) / 100 }));
}

export const SCAN_ACCEPT = "image/png,image/jpeg,image/webp,image/gif,application/pdf,.pdf,.png,.jpg,.jpeg,.webp";
export const SCAN_MAX_BYTES = 8 * 1024 * 1024;

/** Message for a file that cannot be sent, or null when it can. */
export function scanFileProblem(file: { size: number; type: string; name: string }): string | null {
  if (file.size > SCAN_MAX_BYTES) return "The file is larger than 8 MB.";
  const ok = /^(image\/(png|jpeg|webp|gif)|application\/pdf)$/.test(file.type) || /\.(png|jpe?g|webp|gif|pdf)$/i.test(file.name);
  return ok ? null : "Choose an image (PNG or JPEG) or a PDF.";
}
