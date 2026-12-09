"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { toast } from "@/components/ui/toast";
import { api, screensApi } from "@/lib/api";
import { amount, amountInt } from "@/lib/format";
import { chosen, initialTicks, planRows, planTotal, type PlanRow } from "@/lib/budget-plan";
import { toneSlot } from "@/lib/tone";
import { cn } from "@/lib/utils";

/** "Plan from averages": tick the categories to follow, adjust the amounts, see the total against the
 *  average monthly income, and create them all in one request with one Undo. */
export function PlanFromAverages({ open, onOpenChange, startDate }: { open: boolean; onOpenChange: (o: boolean) => void; startDate: string }) {
  const qc = useQueryClient();
  const spending = useQuery({ queryKey: ["category-averages", 6, "expense"], queryFn: () => screensApi.categoryAverages(6, "expense"), enabled: open });
  const income = useQuery({ queryKey: ["category-averages", 6, "income"], queryFn: () => screensApi.categoryAverages(6, "income"), enabled: open });
  const rows = useMemo(() => planRows(spending.data?.categories ?? []), [spending.data]);
  // Ticks start from the rows that have a suggestion and no budget; an edit replaces them.
  const [ticked, setTicked] = useState<Set<string> | null>(null);
  const [text, setText] = useState<Record<string, string>>({});
  const ticks = useMemo(() => ticked ?? initialTicks(rows), [ticked, rows]);
  const picked = useMemo(() => chosen(rows, ticks, text), [rows, ticks, text]);
  const totals = planTotal(picked, income.data?.total.monthly_average ?? null);
  const invalid = rows.filter((r) => ticks.has(r.id) && !picked.some((p) => p.id === r.id));
  const byId = useMemo(() => new Map(rows.map((r) => [r.id, r])), [rows]);

  const create = useMutation({
    mutationFn: () =>
      api.createBudgets(picked.map((p) => ({ name: byId.get(p.id)?.name ?? "Budget", category_id: p.id, amount: p.amount, period: "monthly", start_date: startDate }))),
    onSuccess: async (made) => {
      await qc.invalidateQueries({ queryKey: ["budgets"] });
      onOpenChange(false);
      setTicked(null);
      setText({});
      const ids = made.map((b) => b.id);
      toast.add({
        title: `${made.length} ${made.length === 1 ? "budget" : "budgets"} created`,
        description: `${amountInt(totals.total)} a month in total`,
        timeout: 8000,
        actionProps: {
          children: "Undo",
          onClick: () => {
            api.deleteBudgets(ids)
              .then(() => qc.invalidateQueries({ queryKey: ["budgets"] }))
              .catch(() => toast.add({ title: "The budgets were not removed", description: "They are still in your plan. Delete them one by one.", type: "error" }));
          },
        },
      });
    },
  });

  const setTick = (id: string, on: boolean) => {
    const next = new Set(ticks);
    if (on) next.add(id); else next.delete(id);
    setTicked(next);
  };
  const selectable = rows.filter((r) => !r.hasBudget);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Plan from averages</DialogTitle>
          <DialogDescription>
            Each amount is the median of the last 6 full months, rounded up. Change any of them, then create the budgets in one step.
          </DialogDescription>
        </DialogHeader>

        {spending.isError ? (
          <ErrorState title="The averages could not be loaded" onRetry={() => spending.refetch()} />
        ) : spending.isPending ? (
          <LoadingBlock><SkeletonRows count={6} /></LoadingBlock>
        ) : rows.length === 0 ? (
          <EmptyState title="Not enough spending to suggest budgets yet" description="Averages appear after a month or two of categorised spending." />
        ) : (
          <>
            <div className="flex items-center justify-between gap-2">
              <span className="type-meta text-muted-foreground">{selectable.length} categories without a budget</span>
              <div className="flex gap-1">
                <Button type="button" variant="ghost" size="sm" onClick={() => setTicked(new Set(selectable.map((r) => r.id)))}>All</Button>
                <Button type="button" variant="ghost" size="sm" onClick={() => setTicked(new Set())}>None</Button>
              </div>
            </div>
            <ul className="-mx-1 flex max-h-[min(52vh,460px)] flex-col overflow-y-auto px-1" aria-label="Categories">
              {rows.map((r) => (
                <PlanLine
                  key={r.id}
                  row={r}
                  on={ticks.has(r.id)}
                  value={text[r.id] ?? (r.suggested != null ? String(r.suggested) : "")}
                  bad={invalid.includes(r)}
                  onTick={(v) => setTick(r.id, v)}
                  onValue={(v) => { setText((t) => ({ ...t, [r.id]: v })); if (!ticks.has(r.id) && !r.hasBudget) setTick(r.id, true); }}
                />
              ))}
            </ul>
            <p aria-live="polite" className={cn("type-meta tabular-nums", totals.over ? "text-destructive" : "text-muted-foreground")}>
              <span className="font-semibold text-foreground">{picked.length} {picked.length === 1 ? "budget" : "budgets"}, {amount(totals.total)} a month</span>
              {totals.income != null
                ? totals.over
                  ? `. That is more than your average income of ${amount(totals.income)} a month.`
                  : `, ${totals.share} % of your average income of ${amount(totals.income)} a month.`
                : ". No income average yet to compare with."}
            </p>
          </>
        )}
        {create.isError && <p role="alert" className="type-meta text-destructive">{create.error instanceof Error ? create.error.message : "The budgets could not be created. None were saved."}</p>}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="button" disabled={picked.length === 0 || invalid.length > 0 || create.isPending} onClick={() => create.mutate()}>
            {create.isPending ? "Creating…" : picked.length === 0 ? "Create budgets" : `Create ${picked.length} ${picked.length === 1 ? "budget" : "budgets"}`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function PlanLine({ row, on, value, bad, onTick, onValue }: { row: PlanRow; on: boolean; value: string; bad: boolean; onTick: (v: boolean) => void; onValue: (v: string) => void }) {
  const id = `plan-${row.id}`;
  return (
    <li className={cn("grid min-h-14 grid-cols-[minmax(0,1fr)_7rem] items-center gap-3 border-t border-border/60 py-1.5 first:border-t-0", row.depth > 0 && "pl-5")}>
      <label htmlFor={id} className={cn("flex min-h-11 min-w-0 cursor-pointer items-center gap-3", row.hasBudget && "cursor-default opacity-60")}>
        <Checkbox id={id} checked={on} disabled={row.hasBudget} onCheckedChange={(v) => onTick(v === true)} />
        <span className="flex min-w-0 flex-col">
          <span className="flex min-w-0 items-center gap-2 text-[14px] font-semibold">
            <span className="tone-dot" data-tone={toneSlot(row.tone ?? -1)} aria-hidden="true" />
            <span className="truncate" translate="no">{row.name}</span>
          </span>
          <span className="type-caption tabular-nums text-muted-foreground">
            {row.hasBudget ? "Already has a budget" : `Average ${amountInt(row.average)}, median ${amountInt(row.median)}`}
          </span>
        </span>
      </label>
      <Input
        aria-label={`Monthly amount for ${row.name}`}
        aria-invalid={bad || undefined}
        inputMode="decimal"
        disabled={row.hasBudget}
        value={row.hasBudget ? "" : value}
        onChange={(e) => onValue(e.target.value)}
        className="h-11 text-right tabular-nums"
      />
    </li>
  );
}
