// The rule for "use this category for my other payments from the same merchant", shared by the
// transaction sheet and the category popover on a row. No React, node-testable.

/** More other payments than this ask "Change N payments?" before they change. */
export const CONFIRM_ABOVE = 20;

/** Whether the change reaches other payments without being asked first. Up to CONFIRM_ABOVE others it
 *  does (the sheet's box is ticked by default and the saved toast says how many moved); above it, the
 *  caller asks once more. Nothing to apply when there are no others. */
export function applyAllRule(others: number): "none" | "default-on" | "confirm" {
  if (others <= 0) return "none";
  return others > CONFIRM_ABOVE ? "confirm" : "default-on";
}

/** The one line the confirm step adds: saving a category for a merchant also files its future payments. */
export function futureLine(merchant: string): string {
  return `Future payments from ${merchant} will also get this category.`;
}
