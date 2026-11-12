"use client";

import { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { api, ApiError, CurrencyMismatchDetail } from "@/lib/api";

const TRADE_TYPES = ["buy", "sell", "deposit", "withdraw"] as const;
type TradeType = (typeof TRADE_TYPES)[number];

function emptyForm(initial?: TradeInitial) {
  return {
    symbol: initial?.symbol ?? "",
    type: (initial?.type ?? "buy") as TradeType,
    quantity: "",
    price: "",
    currency: initial?.currency ?? "USD",
    date: new Date().toISOString().split("T")[0],
    fees: "",
    deduct_from_cash: true,
  };
}

function isCurrencyMismatch(detail: unknown): detail is CurrencyMismatchDetail {
  return !!detail && typeof detail === "object" && (detail as { error?: string }).error === "currency_mismatch";
}

/** Starting values when the dialog opens from a holding (Sell, Buy more). */
export interface TradeInitial {
  symbol?: string;
  type?: TradeType;
  currency?: string;
}

interface TradeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSuccess: () => void;
  initial?: TradeInitial;
}

/** Record a trade or a cash movement. */
export function TradeDialog({ open, onOpenChange, onSuccess, initial }: TradeDialogProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>{open && <TradeForm initial={initial} onOpenChange={onOpenChange} onSuccess={onSuccess} />}</DialogContent>
    </Dialog>
  );
}

function TradeForm({ initial, onOpenChange, onSuccess }: { initial?: TradeInitial; onOpenChange: (o: boolean) => void; onSuccess: () => void }) {
  const [form, setForm] = useState(() => emptyForm(initial));
  const [error, setError] = useState("");
  const [mismatch, setMismatch] = useState<CurrencyMismatchDetail | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const cash = form.type === "deposit" || form.type === "withdraw";

  const submit = async (confirmCurrency: boolean) => {
    if (!form.quantity || (!cash && !form.symbol)) {
      setError(cash ? "Enter an amount." : "Enter a ticker and the number of units.");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      await api.trade({
        symbol: cash ? "CASH" : form.symbol.toUpperCase().trim(),
        type: form.type,
        quantity: parseFloat(form.quantity.replace(",", ".")),
        price: form.price ? parseFloat(form.price.replace(",", ".")) : undefined,
        currency: form.currency,
        date: form.date || undefined,
        fees: form.fees ? parseFloat(form.fees.replace(",", ".")) : 0,
        deduct_from_cash: form.deduct_from_cash,
        confirm_currency: confirmCurrency,
      });
      onOpenChange(false);
      onSuccess();
    } catch (e) {
      if (e instanceof ApiError && isCurrencyMismatch(e.detail)) setMismatch(e.detail);
      else setError(e instanceof Error ? e.message : "The trade did not go through.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <>
      <DialogHeader>
        <DialogTitle>Add trade</DialogTitle>
        <DialogDescription>Buys and sells change your holdings. Deposits and withdrawals change your cash.</DialogDescription>
      </DialogHeader>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          void submit(false);
        }}
      >
        <SegmentedControl
          aria-label="Kind"
          value={form.type}
          onValueChange={(type) => {
            setForm({ ...form, type });
            setMismatch(null);
          }}
          options={TRADE_TYPES.map((t) => ({ value: t, label: t === "withdraw" ? "Withdraw" : t.charAt(0).toUpperCase() + t.slice(1) }))}
          className="w-full [&>*]:flex-1"
        />
        {!cash && (
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="trade-new-symbol">Ticker</Label>
            <Input
              id="trade-new-symbol"
              placeholder="VWRL.SW, AAPL…"
              autoCapitalize="characters"
              value={form.symbol}
              onChange={(e) => {
                setForm({ ...form, symbol: e.target.value });
                setMismatch(null);
              }}
            />
          </div>
        )}
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="trade-new-qty">{cash ? "Amount" : "Units"}</Label>
            <Input id="trade-new-qty" inputMode="decimal" value={form.quantity} onChange={(e) => setForm({ ...form, quantity: e.target.value })} />
          </div>
          {!cash && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="trade-new-price">Price</Label>
              <Input id="trade-new-price" inputMode="decimal" placeholder="Market price" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} />
            </div>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="trade-new-date">Date</Label>
            <Input id="trade-new-date" type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="trade-new-currency">Currency</Label>
            <select
              id="trade-new-currency"
              className="h-[46px] rounded-lg border border-input bg-card px-3 text-base md:h-10 md:text-sm"
              value={form.currency}
              onChange={(e) => {
                setForm({ ...form, currency: e.target.value });
                setMismatch(null);
              }}
            >
              {["USD", "CHF", "EUR", "GBP", "KRW"].map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </div>
        </div>

        {mismatch && (
          <div role="alert" className="flex flex-col gap-2.5 rounded-2xl border border-warning/40 bg-warning/10 p-3.5">
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
              <p className="type-meta text-foreground">{mismatch.message}</p>
            </div>
            <Button type="button" variant="outline" onClick={() => void submit(true)} disabled={submitting}>
              Use {mismatch.quote_currency} instead
            </Button>
          </div>
        )}
        {error && (
          <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 type-meta text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" disabled={submitting}>
            {submitting ? "Saving…" : "Save trade"}
          </Button>
        </DialogFooter>
      </form>
    </>
  );
}
