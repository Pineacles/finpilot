"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { screensApi } from "@/lib/api";
import type { AccountRow } from "@/lib/finance-types";

/** Pick the bank account that pays a card's bill. The payment is recorded as a transfer. */
export function PaidFromDialog({
  card,
  banks,
  open,
  onOpenChange,
}: {
  card: AccountRow;
  banks: AccountRow[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const qc = useQueryClient();
  const [choice, setChoice] = useState(card.settlement_account_id ?? "");
  const save = useMutation({
    mutationFn: () => screensApi.setCardSettlement(card.id, choice || null),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["accounts"] });
      onOpenChange(false);
    },
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Paid from</DialogTitle>
          <DialogDescription>
            The bank account that settles {card.name}. That payment is booked as a transfer, never as spending.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          <Label htmlFor="paid-from">Bank account</Label>
          <select
            id="paid-from"
            value={choice}
            onChange={(e) => setChoice(e.target.value)}
            className="h-11 rounded-lg border border-input bg-card px-3 text-base md:h-10 md:text-sm"
          >
            <option value="">Not set</option>
            {banks.map((b) => (
              <option key={b.id} value={b.id} translate="no">
                {b.name}
              </option>
            ))}
          </select>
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
          <Button onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending ? "Saving…" : "Save changes"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
