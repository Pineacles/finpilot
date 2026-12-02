// The note under a month when card spending is not itemised yet. No imports, so node --test runs it.

/** "CHF 1'234.50 of card spending not itemised yet", or null when nothing is missing. `fmt` formats the amount. */
export function cardGapNote(gaps: { month: string; amount: number }[] | undefined, month: string | null | undefined, fmt: (v: number) => string): string | null {
  if (!gaps || !month) return null;
  const hit = gaps.find((g) => g.month === month);
  if (!hit || !(hit.amount > 0)) return null;
  return `CHF ${fmt(hit.amount)} of card spending not itemised yet`;
}
