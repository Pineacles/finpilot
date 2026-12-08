// "Where this came from" (DESIGN.md section 7): the provenance of a transaction as plain steps.
// Pure and erasable TypeScript, so node --test can run provenance.test.mjs.

import { dayMonth, fullDate, time } from "./format.ts";
import type { TransactionDetail } from "./types.ts";

export type StepIcon = "mail" | "clock" | "file" | "pen" | "tag" | "repeat" | "link" | "alert";
export interface ProvenanceStep { icon: StepIcon; title: string; text: string }

/** viseca_push becomes "Viseca push"; empty becomes "unknown". */
export function sourceName(source: string | null | undefined): string {
  const s = (source ?? "").replace(/[_-]+/g, " ").trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "unknown";
}

const CATEGORY_BY: Record<string, string> = {
  user: "You chose this category.",
  rule: "A rule you made set this category.",
  merchant: "The merchant list set this category.",
  history: "Finpilot copied the category from earlier transactions of this merchant.",
  classifier: "Finpilot guessed this category.",
  ai: "An AI model suggested this category.",
  agent: "Your assistant set this category.",
  card: "Your card issuer printed this category on the statement.",
  trip: "A trip you confirmed set this category.",
};

const MONTH = new Intl.DateTimeFormat("en-CH", { month: "long", timeZone: "Europe/Zurich" });

export function provenanceSteps(d: TransactionDetail): ProvenanceStep[] {
  const p = d.provenance;
  const steps: ProvenanceStep[] = [];

  for (const n of p.notifications) {
    steps.push({
      icon: "mail",
      title: `Notification from ${sourceName(n.source)}`,
      text: `${dayMonth(n.received_at)} ${time(n.received_at)}. Read automatically.`,
    });
  }
  if (p.import_batch) {
    const b = p.import_batch;
    const period = b.period_start && b.period_end ? `${fullDate(b.period_start)} to ${fullDate(b.period_end)}` : "no period given";
    steps.push({ icon: "file", title: `Statement ${b.file_name}`, text: `${sourceName(b.connector)}, ${period}.` });
  } else if (p.notifications.length === 0) {
    steps.push({
      icon: p.source === "manual" ? "pen" : "link",
      title: p.source === "manual" ? "Added by hand" : `Source: ${sourceName(p.source)}`,
      text: p.source === "manual" ? "Someone entered it in Finpilot." : "It arrived through this connection.",
    });
  }
  if (d.status === "pending") {
    steps.push({
      icon: "clock",
      title: "Pending",
      text: `Waits for the statement. It already counts toward ${MONTH.format(new Date(`${d.date}T12:00:00Z`))}.`,
    });
  }
  if (d.amount_estimated) {
    steps.push({ icon: "alert", title: "Estimated amount", text: "The statement line will replace it with the exact amount." });
  }
  for (const e of p.merge_history) {
    steps.push({
      icon: "file",
      title: e.event === "merged" ? "Statement line matched" : `Statement: ${sourceName(e.event)}`,
      text: e.at ? `${fullDate(e.at)}. ${Object.keys(e.replaced).length ? `Updated ${Object.keys(e.replaced).map((k) => k.replace(/_/g, " ")).join(", ")}.` : "Nothing had to change."}` : "Nothing had to change.",
    });
  }
  if (p.category_source && d.category_id) {
    steps.push({ icon: "tag", title: "Category", text: CATEGORY_BY[p.category_source] ?? "Set automatically." });
  }
  if (p.transfer_peer_id) steps.push({ icon: "repeat", title: "Transfer", text: "Paired with the other side of the move. It does not count as spending." });
  if (p.card_statement_id) steps.push({ icon: "link", title: "Card bill", text: "Part of a card bill." });
  if (d.original_amount != null && d.original_currency) {
    steps.push({ icon: "link", title: "Foreign currency", text: `Paid as ${d.original_currency} ${Math.abs(d.original_amount).toFixed(2)}.` });
  }
  return steps;
}

/** The sentence under the category field. */
export function categoryRuleNote(source: string | null | undefined, merchant: string, category: string | null): string | null {
  if (!category || !source) return null;
  if (source === "rule" || source === "merchant") return `Rule: ${merchant} is always ${category}.`;
  return CATEGORY_BY[source] ?? null;
}
