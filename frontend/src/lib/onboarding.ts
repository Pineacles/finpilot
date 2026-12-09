// First-run guide: which step is next and what the forms accept. Pure (no React, no fetch).

export const STEPS = ["account", "data", "budget"] as const;
export type Step = (typeof STEPS)[number];

export const STEP_LABEL: Record<Step, string> = {
  account: "Add an account",
  data: "Add transactions",
  budget: "Set a budget",
};

/** The guide shows only to someone with no accounts who has not skipped it. Once it has started it
 *  stays until finished or skipped, even though the first step creates an account. */
export function showGuide(input: { loaded: boolean; accountCount: number; dismissed: boolean; started: boolean }): boolean {
  if (!input.loaded || input.dismissed) return false;
  return input.started || input.accountCount === 0;
}

export function nextStep(step: Step): Step | null {
  const i = STEPS.indexOf(step);
  return i < STEPS.length - 1 ? STEPS[i + 1] : null;
}

/** An amount typed by a person: digits with an optional decimal point or comma, up to two decimals. */
export function parseAmount(text: string, opts: { allowNegative?: boolean; allowEmpty?: boolean } = {}): { ok: true; value: number | null } | { ok: false; error: string } {
  const t = text.trim().replace(/['’\s]/g, "").replace(",", ".");
  if (t === "") return opts.allowEmpty ? { ok: true, value: null } : { ok: false, error: "Enter an amount." };
  const re = opts.allowNegative ? /^-?\d{1,12}(\.\d{1,2})?$/ : /^\d{1,12}(\.\d{1,2})?$/;
  if (!re.test(t)) return { ok: false, error: "Use digits with at most two decimals, like 1250.50." };
  const value = Number(t);
  if (!opts.allowNegative && value <= 0) return { ok: false, error: "The amount must be above zero." };
  return { ok: true, value };
}

/** First day of the month of `today` (YYYY-MM-DD), where a new monthly budget starts. */
export function monthStart(today: string): string {
  return `${today.slice(0, 7)}-01`;
}
