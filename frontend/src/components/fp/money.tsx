"use client";

import { cn } from "@/lib/utils";
import { moneyParts } from "@/lib/format";
import { useCountUpText } from "@/hooks/use-count-up";

// Money is never ambiguous (DESIGN.md sections 4 and 8). One component renders every amount:
// the sign is U+2212, the currency is a raised span in figures and absent in rows and tables,
// and the transaction state changes shape and colour, never colour alone.

export type MoneySize = "hero" | "lg" | "md" | "sm" | "row" | "body";
export type MoneyState = "booked" | "pending" | "income" | "transfer" | "estimate";
export type MoneyTone = "foreground" | "gain" | "loss" | "muted" | "auto";

const SIZE_CLASS: Record<MoneySize, string> = {
  hero: "type-figure-hero",
  lg: "type-figure-lg",
  md: "type-figure",
  sm: "type-figure-sm",
  row: "text-[14.5px] font-[640] tabular-nums",
  body: "type-body font-semibold tabular-nums",
};

const FIGURES: ReadonlySet<MoneySize> = new Set(["hero", "lg", "md", "sm"]);

export interface MoneyProps {
  value: number;
  /** Figure sizes show the currency as a raised prefix; row and body leave it out. */
  size?: MoneySize;
  /** A code to show, or false to hide it even on a figure. Defaults to CHF on figures, none on rows. */
  currency?: string | false;
  /** booked: foreground. pending: dotted underline. income: gain with a leading +.
   *  transfer: muted. estimate: leading approximately sign. */
  state?: MoneyState;
  /** Overrides the colour the state implies. "auto" colours by sign (gain above zero, loss below). */
  tone?: MoneyTone;
  /** Leading + for money in. Implied by state="income". */
  showPlus?: boolean;
  className?: string;
}

const TONE_CLASS: Record<MoneyTone, string> = {
  foreground: "text-foreground",
  gain: "text-gain",
  loss: "text-loss",
  muted: "text-muted-foreground",
  auto: "",
};

export function Money({ value, size = "row", currency, state = "booked", tone, showPlus, className }: MoneyProps) {
  const figure = FIGURES.has(size);
  const plus = showPlus || state === "income";
  const cur = currency === undefined ? (figure ? "CHF" : false) : currency;
  const real = moneyParts(value, { currency: cur, showPlus: plus });
  // Figures count to a new value (written into the text node, no re-render per frame); the label
  // and the text React renders are always the real one.
  const figureRef = useCountUpText(value, figure, (n) => {
    const p = moneyParts(n, { currency: cur, showPlus: plus });
    return p.sign + p.digits;
  });
  const code = real.currency;

  let toneClass = "text-foreground";
  if (state === "pending") toneClass = "amount-pending";
  else if (state === "income") toneClass = "text-gain";
  else if (state === "transfer") toneClass = "text-muted-foreground font-[560]";
  if (tone === "auto") toneClass = value > 0 ? "text-gain" : value < 0 ? "text-loss" : "text-foreground";
  else if (tone) toneClass = TONE_CLASS[tone];

  const spoken = `${real.sign === "−" ? "minus " : real.sign === "+" ? "plus " : ""}${real.digits}${real.currency ? ` ${real.currency}` : ""}${
    state === "pending" ? ", pending" : state === "estimate" ? ", estimate" : ""
  }`;

  return (
    <span className={cn("whitespace-nowrap", SIZE_CLASS[size], toneClass, className)} aria-label={spoken}>
      <span aria-hidden="true">
        {code && (
          <span className="mr-[0.28em] align-[0.32em] text-[0.5em] font-[560] tracking-[0.02em] text-muted-foreground">
            {code}
          </span>
        )}
        {state === "estimate" && <span>{"≈ "}</span>}
        <span ref={figureRef}>{real.sign + real.digits}</span>
      </span>
    </span>
  );
}
