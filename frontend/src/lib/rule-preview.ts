// What a merchant rule's patterns would catch among the old transactions (the preview under the
// "New rule" form). The server does the matching; this only words the answer.

export interface PatternPreview {
  pattern: string;
  allowed: boolean;
  problems: string[];
  matched: number;
  uncategorized: number;
  auto_categorized: number;
  hand_set: number;
  receiver_count: number;
  receivers: string[];
}

export interface MerchantPreview { items: PatternPreview[]; note: string }

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** One line per pattern: how many old transactions it matches and who set their category. */
export function describePattern(p: PatternPreview): string {
  if (!p.allowed) return p.problems[0] ?? "This pattern is too broad to save.";
  if (p.matched === 0) return "Matches no old transaction. It will apply to new imports.";
  const parts = [
    plural(p.matched, "transaction", "transactions"),
    `${p.uncategorized} uncategorized`,
    `${p.auto_categorized} automatic`,
    `${p.hand_set} set by you (never changed)`,
  ];
  return parts.join(", ");
}

/** A warning when one pattern catches several different receivers: it is probably too broad. */
export function broadWarning(p: PatternPreview): string | null {
  if (!p.allowed || p.receiver_count <= 1) return null;
  const names = p.receivers.join(", ");
  return `Catches ${p.receiver_count} different receivers (${names}${p.receiver_count > p.receivers.length ? ", ..." : ""}). Use the exact name of one merchant.`;
}
