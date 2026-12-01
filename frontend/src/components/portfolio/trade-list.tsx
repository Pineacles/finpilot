"use client";

import { useState } from "react";
import { History, Pencil, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { TradeDeleteDialog, TradeEditDialog } from "@/components/portfolio/trade-edit-dialog";
import { amount, fullDate } from "@/lib/format";
import type { Trade } from "@/lib/types";

const KIND: Record<string, string> = {
  buy: "Buy", sell: "Sell", deposit: "Deposit", withdraw: "Withdrawal", dividend: "Dividend", fee: "Fee", interest: "Interest",
};

const SHOWN = 8;

function Actions({ trade, onEdit, onDelete }: { trade: Trade; onEdit: () => void; onDelete: () => void }) {
  const label = `${KIND[trade.type] ?? trade.type} ${trade.symbol} ${fullDate(trade.date)}`;
  return (
    <span className="flex justify-end gap-1">
      <Button variant="ghost" size="icon" aria-label={`Edit ${label}`} onClick={onEdit}>
        <Pencil aria-hidden="true" />
      </Button>
      <Button variant="ghost" size="icon" aria-label={`Delete ${label}`} onClick={onDelete}>
        <Trash2 aria-hidden="true" />
      </Button>
    </span>
  );
}

/** Every trade, newest first, with edit and delete (none when `readOnly`, as on the public page).
 *  Filter to the selected holding or show all. */
export function TradeList({ trades, symbol, currency, readOnly = false }: { trades: Trade[]; symbol: string | null; currency: string; readOnly?: boolean }) {
  const [scope, setScope] = useState<"all" | "holding">("all");
  const [all, setAll] = useState(false);
  const [editing, setEditing] = useState<Trade | null>(null);
  const [deleting, setDeleting] = useState<Trade | null>(null);

  const scoped = scope === "holding" && symbol ? trades.filter((t) => t.symbol === symbol) : trades;
  const sorted = [...scoped].sort((a, b) => b.date.localeCompare(a.date));
  const rows = all ? sorted : sorted.slice(0, SHOWN);
  return (
    <Card id="trades">
      <CardHeading
        icon={History}
        kind="invest"
        title="Trades"
        action={
          symbol ? (
            <SegmentedControl
              aria-label="Trades shown"
              size="sm"
              value={scope}
              onValueChange={setScope}
              options={[
                { value: "all", label: "All" },
                { value: "holding", label: symbol.split(".")[0], ariaLabel: `Only ${symbol}` },
              ]}
            />
          ) : undefined
        }
      />
      {sorted.length === 0 ? (
        <div className="px-(--card-spacing)">
          <EmptyState icon={History} title={readOnly ? "No trades yet" : "Add a trade to start your history"} description={readOnly ? undefined : "Buys, sells and dividends are listed here, and you can correct any of them."} />
        </div>
      ) : (
        <>
          <div className="hidden px-(--card-spacing) md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Date</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Holding</TableHead>
                  <TableHead className="text-right">Units</TableHead>
                  <TableHead className="text-right">Price</TableHead>
                  <TableHead className="text-right">Total ({currency})</TableHead>
                  {!readOnly && (
                    <TableHead>
                      <span className="sr-only">Actions</span>
                    </TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((t) => (
                  <TableRow key={t.id} className="min-h-[52px]">
                    <TableCell className="tabular-nums">{fullDate(t.date)}</TableCell>
                    <TableCell>
                      <Badge variant="neutral">{KIND[t.type] ?? t.type}</Badge>
                    </TableCell>
                    <TableCell className="mono" translate="no">{t.symbol}</TableCell>
                    <TableCell className="text-right tabular-nums">{t.symbol === "CASH" ? "" : t.quantity}</TableCell>
                    <TableCell className="text-right tabular-nums">{t.symbol === "CASH" ? "" : `${amount(t.price)} ${t.currency}`}</TableCell>
                    <TableCell className="text-right font-semibold tabular-nums">{amount(t.total_chf)}</TableCell>
                    {!readOnly && (
                      <TableCell>
                        <Actions trade={t} onEdit={() => setEditing(t)} onDelete={() => setDeleting(t)} />
                      </TableCell>
                    )}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <ul className="flex flex-col px-(--card-spacing) md:hidden">
            {rows.map((t) => (
              <li key={t.id} className="flex min-h-[60px] items-center gap-2 border-t border-border/60 py-2 first:border-t-0">
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="text-[14px] font-semibold">
                    {KIND[t.type] ?? t.type} <span className="mono" translate="no">{t.symbol}</span>
                  </span>
                  <span className="type-meta text-muted-foreground tabular-nums">
                    {fullDate(t.date)}
                    {t.symbol !== "CASH" ? `, ${t.quantity} × ${amount(t.price)}` : ""}
                  </span>
                </span>
                <span className="text-[14.5px] font-[640] tabular-nums">{amount(t.total_chf)}</span>
                {!readOnly && <Actions trade={t} onEdit={() => setEditing(t)} onDelete={() => setDeleting(t)} />}
              </li>
            ))}
          </ul>
          {sorted.length > SHOWN && (
            <div className="px-(--card-spacing)">
              <Button variant="ghost" size="sm" onClick={() => setAll((v) => !v)}>
                {all ? "Show fewer" : `Show all ${sorted.length}`}
              </Button>
            </div>
          )}
        </>
      )}
      {!readOnly && <TradeEditDialog trade={editing} onOpenChange={(o) => !o && setEditing(null)} />}
      {!readOnly && <TradeDeleteDialog trade={deleting} onOpenChange={(o) => !o && setDeleting(null)} />}
    </Card>
  );
}
