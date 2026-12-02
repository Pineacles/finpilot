"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, ShieldCheck } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { CardHeading } from "@/components/fp/card-heading";
import { screensApi } from "@/lib/api";
import { amount } from "@/lib/format";
import { parseNumber } from "@/lib/loan";
import type { Reserve } from "@/lib/finance-types";

const STATE_WORD: Record<Reserve["state"], { label: string; variant: "neutral" | "transfer" | "ok" }> = {
  unknown: { label: "No spending yet", variant: "neutral" },
  low: { label: "Building up", variant: "neutral" },
  building: { label: "On the way", variant: "transfer" },
  reached: { label: "Reached", variant: "ok" },
};

/** Cash on the bank accounts as months of usual spending, against a target the owner can change. */
export function ReserveCard() {
  const qc = useQueryClient();
  const reserve = useQuery({ queryKey: ["reserve"], queryFn: screensApi.reserve });
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const save = useMutation({
    mutationFn: (months: number) => screensApi.setReserveTarget(months),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["reserve"] });
      setEditing(false);
    },
  });
  const r = reserve.data;
  if (!r) return null;
  const target = parseNumber(text);
  const valid = target !== null && target > 0 && target <= 120;
  const fill = r.months === null ? 0 : Math.min(r.months / r.target_months, 1);
  const word = STATE_WORD[r.state];
  return (
    <Card>
      <CardHeading
        icon={ShieldCheck}
        kind="worth"
        title="Cash reserve"
        action={<Badge variant={word.variant}>{word.label}</Badge>}
      />
      <CardContent className="flex flex-col gap-3">
        <p className="tabular-nums">
          <span className="text-[22px] font-[640]">{r.months === null ? "n/a" : r.months.toFixed(1)}</span>{" "}
          <span className="text-[14px] text-muted-foreground">months of reserve</span>
        </p>
        <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(fill * 100)} aria-label="Reserve against target">
          <div className="h-full rounded-full bg-primary motion-safe:transition-[width] motion-safe:duration-500" style={{ width: `${fill * 100}%` }} />
        </div>
        {editing ? (
          <form
            className="flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (valid) save.mutate(target);
            }}
          >
            <Input aria-label="Target in months" inputMode="decimal" value={text} onChange={(e) => setText(e.target.value)} className="w-24" autoFocus />
            <span className="type-meta text-muted-foreground">months</span>
            <Button type="submit" size="sm" disabled={!valid || save.isPending}>Save</Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
          </form>
        ) : (
          <div className="flex items-center justify-between gap-2">
            <span className="type-meta text-muted-foreground">
              {amount(r.cash)} cash, target {r.target_months} months{r.spending > 0 ? ` (${amount(r.target_amount)})` : ""}
            </span>
            <Button variant="ghost" size="icon" aria-label="Change the target" onClick={() => { setText(String(r.target_months)); setEditing(true); }}>
              <Pencil aria-hidden="true" />
            </Button>
          </div>
        )}
        {save.isError && <p role="alert" className="type-meta text-destructive">Could not save the target.</p>}
      </CardContent>
    </Card>
  );
}
