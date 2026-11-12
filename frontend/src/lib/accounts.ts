// Pure logic for Accounts and card: grouping, reconcile wording and the card cycle. No imports,
// so node --test runs it.

export type ReconcileStatus = "balanced" | "unverified" | "gap" | "mismatch";

export interface ReconcileWord {
  /** Badge style: ok | warn | bad | neutral. */
  tone: "ok" | "warn" | "bad" | "neutral";
  label: string;
}

/** The word on the status badge. A gap names its amount ("Gap 12.40", `amount` already formatted). */
export function reconcileWord(status: ReconcileStatus, difference: number | null, amount: (v: number) => string): ReconcileWord {
  switch (status) {
    case "balanced":
      return { tone: "ok", label: "Balanced" };
    case "gap":
      return { tone: "warn", label: difference ? `Gap ${amount(Math.abs(difference))}` : "Gap" };
    case "mismatch":
      return { tone: "bad", label: difference ? `Mismatch ${amount(Math.abs(difference))}` : "Mismatch" };
    default:
      return { tone: "neutral", label: "Unverified" };
  }
}

/** Why a status is what it is, in one sentence. */
export function reconcileReason(
  status: ReconcileStatus,
  source: "statement" | "card_bill",
  difference: number | null,
  accepted: boolean,
  reason: string | null,
): string {
  const what = source === "card_bill" ? "bill" : "statement";
  if (accepted) return reason ? `Accepted: ${reason}` : `Accepted as it is.`;
  if (status === "balanced") return `The ${what} total matches what Finpilot holds.`;
  if (status === "unverified") return `No ${what} total to compare yet.`;
  if (difference && difference > 0) return `Finpilot is missing about this much against the ${what}.`;
  if (difference && difference < 0) return `Finpilot holds this much more than the ${what} shows.`;
  return `The ${what} total and Finpilot do not agree.`;
}

export interface AccountLike {
  id: string;
  type: string;
  balance: number;
}

const KIND_LABEL: Record<string, string> = {
  bank: "Bank account",
  credit_card: "Credit card",
  brokerage: "ETFs and shares",
  savings: "Savings account",
};

export function accountKind(type: string): string {
  return KIND_LABEL[type] ?? type.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

/** What the account list shows as the balance: a card shows what is owed (negative), the rest the balance. */
export function listBalance(a: AccountLike & { owed: number | null }): number {
  return a.type === "credit_card" ? -(a.owed ?? Math.abs(a.balance)) : a.balance;
}

export interface TxLike {
  account_id: string;
  date: string;
  amount: number;
  status?: string;
  kind?: string;
}

/** Spent on a card since the last bill, with the pending part. Purchases only (money out, regular).
 *  `since` is the last bill's last purchase day (YYYY-MM-DD), or null for everything given. */
export function cycleSpent(
  transactions: ReadonlyArray<TxLike>,
  cardId: string,
  since: string | null,
): { total: number; pending: number } {
  let total = 0;
  let pending = 0;
  for (const t of transactions) {
    if (t.account_id !== cardId) continue;
    if ((t.kind ?? "regular") !== "regular" || t.status === "void") continue;
    if (since && t.date <= since) continue;
    if (t.amount >= 0) continue;
    total += -t.amount;
    if (t.status === "pending") pending += -t.amount;
  }
  return { total, pending };
}
