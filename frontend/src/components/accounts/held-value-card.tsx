"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PiggyBank } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CardHeading } from "@/components/fp/card-heading";
import { Money } from "@/components/fp/money";
import { screensApi } from "@/lib/api";
import { pctPoints } from "@/lib/format";
import type { AccountRow } from "@/lib/finance-types";

function ValueDialog({ account, open, onOpenChange }: { account: AccountRow; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState(account.held?.basis === "entered" ? String(account.held.value) : "");
  const [day, setDay] = useState("");
  const parsed = Number(value.replace(/['\s]/g, "").replace(",", "."));
  const valid = value.trim() !== "" && Number.isFinite(parsed) && parsed >= 0;
  const save = useMutation({
    mutationFn: () => screensApi.setAccountValue(account.id, parsed, day || undefined),
    onSuccess: async () => {
      await Promise.all([qc.invalidateQueries({ queryKey: ["accounts"] }), qc.invalidateQueries({ queryKey: ["overview"] })]);
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Enter the value</DialogTitle>
          <DialogDescription>What {account.name} is worth, from its statement. Payments after that date add to it.</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <div className="flex flex-col gap-2">
            <Label htmlFor="held-value">Value (CHF)</Label>
            <Input id="held-value" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="held-date">Date (optional, today if empty)</Label>
            <Input id="held-date" type="date" value={day} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setDay(e.target.value)} />
          </div>
          {save.isError && (
            <p role="alert" className="type-meta text-destructive">
              {save.error instanceof Error ? save.error.message : "Could not save."} Try again.
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={!valid || save.isPending}>
            {save.isPending ? "Saving…" : "Save value"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** A pension-like account: value, paid in, gain or loss and return once a value was entered; "paid in" before. */
export function HeldValueCard({ account }: { account: AccountRow }) {
  const [open, setOpen] = useState(false);
  const held = account.held;
  if (!held) return null;
  const entered = held.basis === "entered";
  return (
    <Card>
      <CardHeading
        icon={PiggyBank}
        title={entered ? "Value" : "Paid in"}
        action={
          <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
            {entered ? "Update value" : "Enter value"}
          </Button>
        }
      />
      <CardContent className="grid grid-cols-3 gap-4">
        <div className="flex flex-col gap-1">
          <span className="type-meta text-muted-foreground">{entered ? "Value" : "Paid in"}</span>
          <Money value={held.value} size="md" currency={account.currency} />
        </div>
        {entered && (
          <>
            <div className="flex flex-col gap-1">
              <span className="type-meta text-muted-foreground">Paid in</span>
              <Money value={held.paid_in} size="md" currency={account.currency} />
            </div>
            <div className="flex flex-col gap-1">
              <span className="type-meta text-muted-foreground">{(held.gain ?? 0) < 0 ? "Loss" : "Gain"}</span>
              <Money value={held.gain ?? 0} size="md" currency={account.currency} tone="auto" showPlus />
              {held.return_pct !== null && <span className="type-caption text-muted-foreground">{pctPoints(held.return_pct)}</span>}
            </div>
          </>
        )}
        {!entered && <p className="type-meta col-span-2 self-end text-muted-foreground">Enter the value from the statement to see gain or loss.</p>}
      </CardContent>
      {open && <ValueDialog key={held.value} account={account} open={open} onOpenChange={setOpen} />}
    </Card>
  );
}
