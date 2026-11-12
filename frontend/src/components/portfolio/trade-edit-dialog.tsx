"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { screensApi } from "@/lib/api";
import { fullDate, amount } from "@/lib/format";
import type { Trade } from "@/lib/types";
import type { TradeUpdate } from "@/lib/finance-types";
import { toast } from "@/components/ui/toast";

/** Everything that depends on a trade: positions, cash, the value line, the holding cards. */
export function useRefreshPortfolio() {
  const qc = useQueryClient();
  return () =>
    Promise.all(
      ["portfolio", "trades", "value-timeline", "holding", "overview", "month-summary"].map((k) => qc.invalidateQueries({ queryKey: [k] })),
    );
}

function errorText(e: unknown): string {
  return e instanceof Error && e.message ? e.message : "The change did not go through.";
}

const FULL_EDIT = new Set(["buy", "sell"]);

export function canEditFully(t: Pick<Trade, "type">): boolean {
  return FULL_EDIT.has(t.type);
}

/** Edit one trade. Buys and sells change symbol, side, units, price, fees and date; other rows only their date.
 *  A refused change (for example it would leave a sell without shares) is shown as the server words it. */
export function TradeEditDialog({ trade, onOpenChange }: { trade: Trade | null; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={trade !== null} onOpenChange={onOpenChange}>
      <DialogContent>{trade && <TradeEditForm key={trade.id} trade={trade} onDone={() => onOpenChange(false)} />}</DialogContent>
    </Dialog>
  );
}

function TradeEditForm({ trade, onDone }: { trade: Trade; onDone: () => void }) {
  const refresh = useRefreshPortfolio();
  const full = canEditFully(trade);
  const [form, setForm] = useState({
    symbol: trade.symbol,
    type: trade.type as "buy" | "sell",
    quantity: String(trade.quantity),
    price: String(trade.price),
    fees: String(trade.fees),
    date: trade.date.slice(0, 10),
  });
  const save = useMutation({
    mutationFn: () => {
      const body: TradeUpdate = {};
      if (form.date !== trade.date.slice(0, 10)) body.date = form.date;
      if (full) {
        const sym = form.symbol.trim().toUpperCase();
        if (sym && sym !== trade.symbol) body.symbol = sym;
        if (form.type !== trade.type) body.type = form.type;
        const q = Number(form.quantity.replace(",", "."));
        const p = Number(form.price.replace(",", "."));
        const f = Number(form.fees.replace(",", ".") || "0");
        if (q !== trade.quantity) body.quantity = q;
        if (p !== trade.price) body.price = p;
        if (f !== trade.fees) body.fees = f;
      }
      return screensApi.updateTrade(trade.id, body);
    },
    onSuccess: async () => {
      await refresh();
      toast.add({ title: "Trade updated" });
      onDone();
    },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });
  return (
    <>
      <DialogHeader>
        <DialogTitle>Edit trade</DialogTitle>
        <DialogDescription>
          The position and the cash are worked out again from your trades.
          {!full && " This kind of row only lets you change its date."}
        </DialogDescription>
      </DialogHeader>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {full && (
          <SegmentedControl
            aria-label="Side"
            value={form.type}
            onValueChange={(type) => setForm({ ...form, type })}
            options={[
              { value: "buy", label: "Buy" },
              { value: "sell", label: "Sell" },
            ]}
          />
        )}
        {full && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="trade-symbol">Ticker</Label>
            <Input id="trade-symbol" value={form.symbol} onChange={set("symbol")} autoCapitalize="characters" />
          </div>
        )}
        {full && (
          <div className="grid grid-cols-3 gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="trade-qty">Units</Label>
              <Input id="trade-qty" inputMode="decimal" value={form.quantity} onChange={set("quantity")} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="trade-price">Price ({trade.currency})</Label>
              <Input id="trade-price" inputMode="decimal" value={form.price} onChange={set("price")} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="trade-fees">Fees</Label>
              <Input id="trade-fees" inputMode="decimal" value={form.fees} onChange={set("fees")} />
            </div>
          </div>
        )}
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="trade-date">Date</Label>
          <Input id="trade-date" type="date" value={form.date} onChange={set("date")} />
        </div>
        {save.isError && (
          <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 type-meta text-destructive">
            {errorText(save.error)}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onDone}>
            Cancel
          </Button>
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save changes"}
          </Button>
        </DialogFooter>
      </form>
    </>
  );
}

/** Confirm and delete one trade. A trade that a later sell depends on is refused, and the reason shows here. */
export function TradeDeleteDialog({ trade, onOpenChange }: { trade: Trade | null; onOpenChange: (open: boolean) => void }) {
  return (
    <AlertDialog open={trade !== null} onOpenChange={onOpenChange}>
      <AlertDialogContent>{trade && <TradeDeleteBody key={trade.id} trade={trade} onDone={() => onOpenChange(false)} />}</AlertDialogContent>
    </AlertDialog>
  );
}

function TradeDeleteBody({ trade, onDone }: { trade: Trade; onDone: () => void }) {
  const refresh = useRefreshPortfolio();
  const del = useMutation({
    mutationFn: () => screensApi.deleteTrade(trade.id),
    onSuccess: async () => {
      await refresh();
      toast.add({ title: "Trade deleted" });
      onDone();
    },
  });
  return (
    <>
      <AlertDialogHeader>
        <AlertDialogTitle>Delete this {trade.type}?</AlertDialogTitle>
        <AlertDialogDescription>
          {trade.type === "buy" || trade.type === "sell"
            ? `${trade.quantity} × ${trade.symbol} at ${amount(trade.price)} ${trade.currency} on ${fullDate(trade.date)}. `
            : `${trade.symbol} on ${fullDate(trade.date)}. `}
          The position and the cash are worked out again from the trades that are left.
        </AlertDialogDescription>
      </AlertDialogHeader>
      {del.isError && (
        <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 type-meta text-destructive">
          {errorText(del.error)}
        </p>
      )}
      <AlertDialogFooter>
        <AlertDialogCancel>Keep it</AlertDialogCancel>
        <Button variant="destructive" onClick={() => del.mutate()} disabled={del.isPending}>
          {del.isPending ? "Deleting…" : "Delete trade"}
        </Button>
      </AlertDialogFooter>
    </>
  );
}
