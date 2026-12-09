"use client";

import { BarChart3, ChevronRight } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardHeading } from "@/components/fp/card-heading";
import { ChangeText } from "@/components/fp/change-pill";
import { EmptyState } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { allocation, groupHoldings, tickerShort, type HoldingGroup, type LivePrices } from "@/lib/portfolio";
import { amount, dayMonth, pct, pctPoints, signed } from "@/lib/format";
import { toneSlot, toneVar } from "@/lib/tone";
import type { ColoredPosition } from "@/lib/finance-types";
import { cn } from "@/lib/utils";
import { AlertTriangle } from "lucide-react";

/** Ticker chip with the holding's colour as the corner dot. Neutral fill, never tinted. */
/** A value converted at the last known rate, not today's: a caption under the amount. */
function OldRate({ position }: { position: { fx_rate_date?: string | null } }) {
  const date = position.fx_rate_date ? dayMonth(position.fx_rate_date) : null;
  return (
    <span className="type-caption inline-flex items-center gap-0.5 text-warning" title="Today's exchange rate could not be fetched, so the last known one is used">
      <AlertTriangle className="size-3" aria-hidden="true" />
      {date ? `rate from ${date}` : "old rate"}
    </span>
  );
}

export function HoldingChip({ symbol, tone, className }: { symbol: string; tone: number | null; className?: string }) {
  return (
    <span
      className={cn("tone-chip holding-chip size-10 shrink-0 rounded-[12px] text-[10px] font-bold tracking-[-0.02em] text-foreground", className)}
      data-tone={toneSlot(tone ?? -1)}
    >
      <span aria-hidden="true" className={tickerShort(symbol).length > 4 ? "text-[8.5px]" : undefined}>{tickerShort(symbol)}</span>
      <span className="tone-dot" aria-hidden="true" />
    </span>
  );
}

function AllocationBar({ positions }: { positions: ColoredPosition[] }) {
  const segments = allocation(positions);
  if (segments.length === 0) return null;
  const label = segments.map((s) => `${s.label} ${s.weight.toFixed(1)} percent`).join(", ");
  return (
    <div role="img" aria-label={`Allocation: ${label}`} className="flex h-2.5 gap-0.5 px-(--card-spacing)">
      {segments.map((s) => (
        <span key={s.key} className="h-full rounded-full first:rounded-l-full" style={{ flex: s.weight, background: toneVar(s.tone ?? -1) }} />
      ))}
    </div>
  );
}

function WeightBar({ weight, tone }: { weight: number; tone: number | null }) {
  return (
    <span className="flex items-center justify-end gap-2">
      <span className="h-1 rounded-full" style={{ width: `${Math.max(3, weight * 0.56)}px`, background: toneVar(tone ?? -1) }} aria-hidden="true" />
      <span className="w-[44px] text-right tabular-nums">{weight.toFixed(1)}%</span>
    </span>
  );
}

function GroupTotal({ g }: { g: HoldingGroup<ColoredPosition> }) {
  return (
    <span className={cn("text-[13px] font-semibold tabular-nums", g.pnl > 0 ? "text-gain" : g.pnl < 0 ? "text-loss" : "text-muted-foreground")}>
      {signed(g.pnl)} <span className="font-medium opacity-80">({pct(g.pnlFraction)})</span>
    </span>
  );
}

function groupSummary(g: HoldingGroup<ColoredPosition>): string {
  return `${g.label}: ${g.positions.length} ${g.positions.length === 1 ? "holding" : "holdings"}, ${amount(g.value)}, ${g.weight.toFixed(1)} percent, return ${signed(g.pnl)}${g.partial ? ", some holdings have no exchange rate" : ""}`;
}

function todayFraction(p: ColoredPosition, live: LivePrices): number {
  const q = live[p.symbol];
  return (q ? q.change_pct : p.change_pct) / 100;
}

export interface HoldingsListProps {
  positions: ColoredPosition[];
  live: LivePrices;
  flashes: Record<string, "up" | "down">;
  selected: string | null;
  onSelect: (symbol: string) => void;
}

/** Holdings in groups (ETFs, Stocks, Other), each by weight under a subtotal line: the allocation
 *  bar, then a table (desktop) or rows (phone). The selected row wears the accent. */
export function HoldingsList({ positions, live, flashes, selected, onSelect }: HoldingsListProps) {
  const groups = groupHoldings(positions);
  const rows = groups.flatMap((g) => g.positions);
  return (
    <Card
      // Up and Down move between holdings: focus follows and the card on the right changes with it.
      onKeyDown={(e) => {
        if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
        const here = (e.target as HTMLElement).closest<HTMLElement>("button[data-holding]");
        if (!here) return;
        const all = [...e.currentTarget.querySelectorAll<HTMLElement>("button[data-holding]")].filter((b) => b.offsetParent !== null);
        const next = all[all.indexOf(here) + (e.key === "ArrowDown" ? 1 : -1)];
        if (!next) return;
        e.preventDefault();
        next.focus();
        onSelect(next.dataset.holding as string);
      }}
    >
      <CardHeading
        icon={BarChart3}
        kind="invest"
        title="Holdings"
      />
      {rows.length === 0 ? (
        <div className="px-(--card-spacing)">
          <EmptyState icon={BarChart3} title="Add a trade to see your holdings" description="Each holding shows its weight, value and return." />
        </div>
      ) : (
        <>
          <AllocationBar positions={positions} />
          <div className="hidden px-[calc(var(--card-spacing)-10px)] md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Holding</TableHead>
                  <TableHead className="text-right">Weight</TableHead>
                  <TableHead className="text-right">Value</TableHead>
                  <TableHead className="text-right">Today</TableHead>
                  <TableHead className="text-right">Total return</TableHead>
                </TableRow>
              </TableHeader>
              {groups.map((g) => (
              <TableBody key={g.key} aria-label={groupSummary(g)} className="[&+tbody>tr:first-child>td]:pt-5">
                <TableRow className="hover:bg-transparent">
                  <TableCell className="pb-1.5">
                    <span className="flex items-baseline gap-2">
                      <span className="text-[13px] font-semibold tracking-[-0.005em]">{g.label}</span>
                      <span className="type-caption text-muted-foreground">{g.positions.length}</span>
                    </span>
                  </TableCell>
                  <TableCell className="pb-1.5 text-right type-caption tabular-nums text-muted-foreground">{g.weight.toFixed(1)}%</TableCell>
                  <TableCell className="pb-1.5 text-right text-[13px] font-semibold tabular-nums">{amount(g.value)}{g.partial ? "*" : ""}</TableCell>
                  <TableCell className="pb-1.5" />
                  <TableCell className="pb-1.5 text-right"><GroupTotal g={g} /></TableCell>
                </TableRow>
                {g.positions.map((p) => {
                  const isSel = p.symbol === selected;
                  const cell = cn("relative", isSel && "bg-[color-mix(in_srgb,var(--primary)_9%,transparent)]");
                  return (
                    <TableRow key={p.id} data-selected={isSel ? "true" : undefined} className="relative min-h-[56px] hover:bg-muted/40">
                      <TableCell className={cn(cell, "rounded-l-2xl", isSel && "before:absolute before:inset-y-2 before:left-0 before:w-[3px] before:rounded-full before:bg-primary")}>
                        <button
                          type="button"
                          data-holding={p.symbol}
                          aria-current={isSel ? "true" : undefined}
                          onClick={() => onSelect(p.symbol)}
                          className="flex items-center gap-3 text-left outline-none after:absolute after:inset-0 focus-visible:after:rounded-2xl focus-visible:after:outline-2 focus-visible:after:outline-solid focus-visible:after:outline-ring"
                        >
                          <HoldingChip symbol={p.symbol} tone={p.color_index} />
                          <span className="flex min-w-0 flex-col">
                            <span className="max-w-[26ch] truncate text-[14px] font-semibold" translate="no">
                              {p.name || p.symbol}
                            </span>
                            <span className="mono type-caption text-muted-foreground">
                              {p.symbol}
                              {p.price_stale && (
                                <span className="ml-1.5 inline-flex items-center gap-0.5 font-sans text-warning">
                                  <AlertTriangle className="size-3" aria-hidden="true" />
                                  stale price
                                </span>
                              )}
                            </span>
                          </span>
                        </button>
                      </TableCell>
                      <TableCell className={cell}>
                        <WeightBar weight={p.weight_pct} tone={p.color_index} />
                      </TableCell>
                      <TableCell className={cn(cell, "text-right")}>
                        {p.fx_unavailable ? (
                          <span className="type-meta text-muted-foreground">No rate</span>
                        ) : (
                          <span className="flex flex-col items-end">
                            <Money value={p.market_value} size="row" />
                            {p.fx_rate_last_known && <OldRate position={p} />}
                          </span>
                        )}
                      </TableCell>
                      <TableCell className={cn(cell, "text-right", flashes[p.symbol] === "up" && "flash-up", flashes[p.symbol] === "down" && "flash-down")}>
                        <ChangeText fraction={todayFraction(p, live)} />
                      </TableCell>
                      <TableCell className={cn(cell, "rounded-r-2xl text-right")}>
                        {p.fx_unavailable ? (
                          "–"
                        ) : (
                          <span className="flex flex-col items-end">
                            <span className={cn("text-[13.5px] font-semibold tabular-nums", p.unrealized_pnl > 0 ? "text-gain" : p.unrealized_pnl < 0 ? "text-loss" : "")}>
                              {signed(p.unrealized_pnl)}
                            </span>
                            <span className="type-caption text-muted-foreground tabular-nums">{pctPoints(p.pnl_pct)}</span>
                          </span>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
              ))}
            </Table>
          </div>
          <div className="flex flex-col gap-3 px-[calc(var(--card-spacing)-10px)] md:hidden">
          {groups.map((g) => (
          <section key={g.key} aria-label={groupSummary(g)} className="flex flex-col">
            <div className="flex items-baseline justify-between gap-3 px-2.5 pb-1">
              <span className="flex items-baseline gap-2">
                <span className="text-[13px] font-semibold">{g.label}</span>
                <span className="type-caption text-muted-foreground">{g.positions.length}, {g.weight.toFixed(1)}%</span>
              </span>
              <span className="flex flex-col items-end">
                <span className="text-[13px] font-semibold tabular-nums">{amount(g.value)}{g.partial ? "*" : ""}</span>
                <GroupTotal g={g} />
              </span>
            </div>
          <ul className="flex flex-col">
            {g.positions.map((p) => {
              const isSel = p.symbol === selected;
              return (
                <li key={p.id}>
                  <button
                    type="button"
                    data-holding={p.symbol}
                    aria-current={isSel ? "true" : undefined}
                    onClick={() => onSelect(p.symbol)}
                    className={cn(
                      "press flex min-h-[60px] w-full items-center gap-3 rounded-2xl px-2.5 py-2 text-left outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-ring",
                      isSel && "relative bg-[color-mix(in_srgb,var(--primary)_9%,transparent)] before:absolute before:inset-y-2 before:left-0 before:w-[3px] before:rounded-full before:bg-primary",
                    )}
                  >
                    <HoldingChip symbol={p.symbol} tone={p.color_index} />
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-[14px] font-semibold" translate="no">
                        {p.name || p.symbol}
                      </span>
                      <span className="mono type-caption text-muted-foreground">{p.symbol}, {p.weight_pct.toFixed(1)}%</span>
                    </span>
                    <span className="flex flex-col items-end">
                      <span className="text-[14.5px] font-[640] tabular-nums">{p.fx_unavailable ? "No rate" : amount(p.market_value)}</span>
                      {!p.fx_unavailable && p.fx_rate_last_known && <OldRate position={p} />}
                      <ChangeText fraction={todayFraction(p, live)} className="text-[12.5px]" />
                    </span>
                    <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
          </section>
          ))}
          </div>
          {groups.some((g) => g.partial) && (
            <p className="px-(--card-spacing) type-caption text-muted-foreground">* Without the holdings that have no exchange rate.</p>
          )}
        </>
      )}
    </Card>
  );
}
