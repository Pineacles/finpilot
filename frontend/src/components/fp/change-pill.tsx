import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { cn } from "@/lib/utils";
import { pct, signed } from "@/lib/format";

// One tinted delta pill per card (the card's main change). Changes in rows and tables are plain
// gain or loss text. Colour plus an arrow, never colour alone.

export interface ChangePillProps {
  /** Percent change as a FRACTION (0.0147 is +1.47%). */
  fraction?: number;
  /** Absolute change in money, shown as +45.00 or −45.00. Used when no fraction is given. */
  amount?: number;
  /** Text after the figure, e.g. "vs last month". */
  suffix?: string;
  /** Flip the meaning: for spending, a rise is bad. Default false (a rise is good). */
  invert?: boolean;
  className?: string;
}

export function ChangePill({ fraction, amount, suffix, invert = false, className }: ChangePillProps) {
  const value = fraction ?? amount ?? 0;
  const dir = value > 0 ? "up" : value < 0 ? "down" : "flat";
  const good = invert ? dir === "down" : dir === "up";
  const bad = invert ? dir === "up" : dir === "down";
  const sign = dir === "flat" ? undefined : good ? "gain" : bad ? "loss" : undefined;
  const text = fraction !== undefined ? pct(fraction) : signed(amount ?? 0);
  const Icon = dir === "up" ? ArrowUpRight : dir === "down" ? ArrowDownRight : Minus;
  return (
    <span className={cn("delta", className)} data-sign={sign}>
      <Icon className="size-3.5" aria-hidden="true" />
      <span>{text}</span>
      {suffix && <span className="font-medium opacity-80">{suffix}</span>}
    </span>
  );
}

/** Plain gain or loss text for rows and tables: +1.47% with an arrow and no tint. */
export function ChangeText({ fraction, className }: { fraction: number; className?: string }) {
  const Icon = fraction > 0 ? ArrowUpRight : fraction < 0 ? ArrowDownRight : Minus;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 text-[13px] font-semibold tabular-nums",
        fraction > 0 ? "text-gain" : fraction < 0 ? "text-loss" : "text-muted-foreground",
        className,
      )}
    >
      <Icon className="size-3.5" aria-hidden="true" />
      {pct(fraction)}
    </span>
  );
}
