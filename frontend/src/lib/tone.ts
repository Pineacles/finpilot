// Categorical colour helper (DESIGN.md section 2b). Colour belongs to the entity, never to its
// rank: store the slot on the entity (category, holding, account type) and look it up here.

export const TONE_SLOTS = ["c1", "c2", "c3", "c4", "c5", "c6"] as const;
export type ToneSlot = (typeof TONE_SLOTS)[number] | "cm";

/** Number of equal data hues. Past this, fold the smallest entities into "Other" (cm). */
export const TONE_COUNT = TONE_SLOTS.length;

/** Slot name for a 0-based colour index. Out of range (or negative) is the muted "other" tone. */
export function toneSlot(index: number): ToneSlot {
  return Number.isInteger(index) && index >= 0 && index < TONE_COUNT ? TONE_SLOTS[index] : "cm";
}

/** CSS variable for a slot name or a 0-based index: "var(--chart-3)". Safe in SVG fill and stroke. */
export function toneVar(slot: ToneSlot | number): string {
  const s = typeof slot === "number" ? toneSlot(slot) : slot;
  return s === "cm" ? "var(--chart-muted)" : `var(--chart-${s.slice(1)})`;
}

/** Parse a stored slot ("c3", "chart-3", "3") into a ToneSlot. Anything else is "cm". */
export function parseToneSlot(value: string | number | null | undefined): ToneSlot {
  if (value == null) return "cm";
  const m = /^(?:c|chart-)?([1-6])$/.exec(String(value).trim());
  return m ? (`c${m[1]}` as ToneSlot) : "cm";
}

/** Default account-type colours (net worth split bar and charts only). */
export const ACCOUNT_TYPE_TONE: Record<string, ToneSlot> = {
  bank: "c1",
  checking: "c1",
  savings: "c3",
  credit_card: "c2",
  card: "c2",
  depot: "c4",
  investment: "c4",
};

export function accountTone(type: string): ToneSlot {
  return ACCOUNT_TYPE_TONE[type] ?? "cm";
}

/** Kind colour of an account type, for its icon chip: banks cobalt, cards red, depots orange,
 *  savings and pensions green. */
export type AccountKind = "bank" | "card" | "invest" | "worth";
const ACCOUNT_KIND: Record<string, AccountKind> = {
  bank: "bank", checking: "bank", cash: "bank",
  credit_card: "card", card: "card",
  brokerage: "invest", depot: "invest", investment: "invest",
  savings: "worth", pension: "worth", pillar3a: "worth",
};
export function accountChipKind(type: string): AccountKind {
  return ACCOUNT_KIND[type] ?? "bank";
}
