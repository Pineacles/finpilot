// Names check helpers (pure, so node --test can run names.test.mjs).

import type { NameHow } from "./names-api.ts";

const HOW: Record<NameHow, string> = {
  exact: "Exact match",
  loose: "Loose guess",
  ai: "AI",
  rule: "Your rule",
  you: "You chose",
  none: "Not decided",
};
export function howLabel(how: NameHow): string {
  return HOW[how] ?? how;
}

/** "180 of 340 names checked, covering 92 % of the money". */
export function progressLine(p: { rows: number; checked: number; money_share_checked: number }): string {
  return `${p.checked} of ${p.rows} names checked, covering ${Math.round(p.money_share_checked * 100)} % of the money`;
}

export type NameKeyAction = "next" | "prev" | "rename" | "category" | "check" | "merge";

/** J/K move, E rename, C category, Enter check, M merge. Ignored while typing or with a modifier. */
export function nameKeyAction(e: { key: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; target?: { tagName?: string; isContentEditable?: boolean } | null }): NameKeyAction | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  const tag = e.target?.tagName?.toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return null;
  switch (e.key) {
    case "j": return "next";
    case "k": return "prev";
    case "e": return "rename";
    case "c": return "category";
    case "m": return "merge";
    case "Enter": return "check";
    default: return null;
  }
}

/** The line under a row's merchant: count, total spent and the date span. */
export function spanLabel(first: string, last: string): string {
  return first === last ? first : `${first} to ${last}`;
}
