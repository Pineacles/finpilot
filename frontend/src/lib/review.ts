// Pure logic of the Review screen: tag, explanation and buttons per kind of item. No React,
// erasable TypeScript only (see activity.ts).

import { amount } from "./format.ts";
import type { ReviewItem } from "./types.ts";

export type ReviewActionId =
  | "accept_difference" | "resolve" | "restore" | "move_to_booked" | "swap_match"
  | "assign_account" | "reparse" | "dismiss";

export interface ReviewAction { id: ReviewActionId; label: string }

export interface ReviewView {
  tag: string;
  /** Items about one transaction load it for the title and amount. */
  transactionBacked: boolean;
  title: string | null;
  explanation: string;
  /** The suggested decision first (default button), then the others (outline), Dismiss last (ghost). */
  actions: ReviewAction[];
}

const LABELS: Record<ReviewActionId, string> = {
  accept_difference: "Accept difference",
  resolve: "Accept bill",
  restore: "Restore",
  move_to_booked: "Move to booked",
  swap_match: "Match",
  assign_account: "Choose account",
  reparse: "Read again",
  dismiss: "Dismiss",
};

const ORDER: ReviewActionId[] = [
  "swap_match", "accept_difference", "resolve", "restore", "move_to_booked", "assign_account", "reparse", "dismiss",
];

const KNOWN = new Set<string>(ORDER);

/** The actions the API offers for the item, suggested one first and Dismiss last. */
export function actionsFor(item: Pick<ReviewItem, "actions">): ReviewAction[] {
  return item.actions
    .filter((a): a is ReviewActionId => KNOWN.has(a))
    .sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))
    .map((id) => ({ id, label: LABELS[id] }));
}

function num(v: unknown): number | null {
  const n = typeof v === "number" ? v : typeof v === "string" ? Number(v) : Number.NaN;
  return Number.isFinite(n) ? n : null;
}

const TRANSACTION_REASONS: Record<string, string> = {
  possible_duplicate: "Same amount and date as another transaction. Probably the same payment.",
  ambiguous_match: "A statement line fits two transactions and Finpilot could not tell which one it belongs to.",
  amount_changed: "The statement shows a different amount than the pending purchase.",
  split_rescaled: "The statement amount differs, so the parts of the split were scaled to match. Check the split.",
  not_in_statement: "This pending purchase was not on the statement. Your note or category is still on it.",
  payment_amount_differs: "The bill payment is not the amount of the card bill.",
  settlement_ambiguous: "More than one payment could have paid this card bill.",
};

const BATCH_REASONS: Record<string, string> = {
  statement_rejected: "The statement did not add up and was not imported.",
  import_failed: "The file could not be imported.",
  balance_mismatch: "The statement balance differs from what the transactions add up to.",
  statement_gap: "A statement is missing between this one and the one before.",
};

export function describeReview(item: ReviewItem): ReviewView {
  const actions = actionsFor(item);
  const d = item.detail;
  switch (item.kind) {
    case "batch": {
      const diff = item.difference !== null ? ` Difference: ${amount(item.difference)}.` : "";
      return {
        tag: item.reason === "statement_gap" ? "Statement gap" : "Statement",
        transactionBacked: false,
        title: typeof d.filename === "string" ? d.filename : "Statement",
        explanation: `${BATCH_REASONS[item.reason] ?? "This statement needs a look."}${diff}`,
        actions,
      };
    }
    case "card_statement": {
      const due = num(d.amount_due), items = num(d.items_total);
      const figures = due !== null && items !== null ? ` The bill is ${amount(due)}, the purchases add up to ${amount(items)}.` : "";
      return { tag: "Card bill", transactionBacked: false, title: "Card bill does not match", explanation: `The bill and the purchases on the card differ by ${amount(Math.abs(item.difference ?? 0))}.${figures}`, actions };
    }
    case "transaction":
      return { tag: item.reason === "possible_duplicate" ? "Possible duplicate" : item.reason === "ambiguous_match" ? "Possible match" : "Needs a look", transactionBacked: true, title: null, explanation: TRANSACTION_REASONS[item.reason] ?? "Finpilot is not sure about this one.", actions };
    case "deleted_transaction":
      return { tag: "Deleted", transactionBacked: true, title: null, explanation: "You deleted this transaction. It can be restored for 30 days.", actions };
    case "expired_pending":
      return { tag: "Expired", transactionBacked: true, title: null, explanation: "This pending purchase never showed up on a statement and was removed. A late statement can still bring it back, or you can restore it.", actions };
    case "notification": {
      const unrouted = Array.isArray(item.actions) && item.actions.includes("assign_account");
      const merchant = typeof d.merchant === "string" ? d.merchant : null;
      return {
        tag: unrouted ? "Which account" : "Could not read",
        transactionBacked: false,
        title: merchant ?? "Notification",
        explanation: unrouted
          ? "Finpilot could read the notification but not tell which account it belongs to."
          : "The amount or the merchant could not be read from this notification.",
        actions,
      };
    }
    case "balance_observation": {
      const reported = num(d.reported), ledger = num(d.ledger);
      const figures = reported !== null && ledger !== null ? ` The bank reports ${amount(reported)}, the ledger has ${amount(ledger)}.` : "";
      return { tag: "Balance", transactionBacked: false, title: "Balance differs", explanation: `Something may be missing.${figures} Import the latest statement to close the gap.`, actions };
    }
    case "rule":
      return { tag: "Rule", transactionBacked: false, title: "A rule was switched off", explanation: "It took too long to run several times. Edit the rule under Settings, Rules.", actions };
    case "mail_connection":
      return { tag: "Mail", transactionBacked: false, title: "Mail connection is failing", explanation: "Finpilot could not reach the mailbox several times in a row. New mails are not being read.", actions };
    default:
      return { tag: "Review", transactionBacked: false, title: null, explanation: "This item needs a decision.", actions };
  }
}

/** Recently deleted rows are listed so they can be restored, but they are not waiting for a decision. */
export const NOT_COUNTED_KINDS: ReadonlySet<string> = new Set(["deleted_transaction"]);

/** Items waiting for a decision: the page subtitle and the badge in the navigation. */
export function reviewCount(counts: Record<string, number> | undefined): number {
  if (!counts) return 0;
  return Object.entries(counts).reduce((s, [kind, n]) => (NOT_COUNTED_KINDS.has(kind) ? s : s + n), 0);
}

/** "4 items need a decision" or "Nothing to review". */
export function reviewSubtitle(n: number): string {
  return n === 0 ? "Nothing to review" : `${n} ${n === 1 ? "item needs" : "items need"} a decision`;
}

const COUNT_KEY = "fp:review-count";

/** The review count this browser saw last time, so the phone banner can hold its place on a reload
 *  instead of pushing the page down when the count arrives. 0 when unknown. */
export function readReviewCountCache(): number {
  try {
    const n = typeof localStorage === "undefined" ? 0 : Number(localStorage.getItem(COUNT_KEY));
    return Number.isInteger(n) && n > 0 ? n : 0;
  } catch {
    return 0;
  }
}

export function writeReviewCountCache(count: number): void {
  try {
    if (typeof localStorage === "undefined") return;
    if (count > 0) localStorage.setItem(COUNT_KEY, String(count));
    else localStorage.removeItem(COUNT_KEY);
  } catch {
    // Storage blocked: the banner simply appears when the count arrives.
  }
}
