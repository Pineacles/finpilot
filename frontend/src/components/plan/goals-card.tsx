"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Flag, Plus, Target } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CardSkeleton } from "@/components/fp/page-skeletons";
import { IconChip } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { api } from "@/lib/api";
import { amount, fullDate, zurichDay } from "@/lib/format";
import { goalMonthly, goalPercent } from "@/lib/plan";
import { ReserveCard } from "@/components/plan/reserve-card";

function NewGoal({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ name: "", target: "", current: "", date: "" });
  const create = useMutation({
    mutationFn: () => api.createGoal({
      name: f.name.trim(), target_amount: Number(f.target.replace(",", ".")),
      current_amount: f.current ? Number(f.current.replace(",", ".")) : undefined, target_date: f.date || undefined,
    }),
    onSuccess: async () => { await qc.invalidateQueries({ queryKey: ["goals"] }); setF({ name: "", target: "", current: "", date: "" }); onOpenChange(false); },
  });
  const bad = !f.name.trim() || !(Number(f.target.replace(",", ".")) > 0);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader><DialogTitle>New goal</DialogTitle><DialogDescription>Set a target and, if you like, a date. Finpilot works out what to put aside each month.</DialogDescription></DialogHeader>
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (!bad) create.mutate(); }}>
          <div className="flex flex-col gap-1.5"><Label htmlFor="g-name">Name</Label><Input id="g-name" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="Emergency fund" /></div>
          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-1.5"><Label htmlFor="g-target">Target (CHF)</Label><Input id="g-target" inputMode="decimal" value={f.target} onChange={(e) => setF({ ...f, target: e.target.value })} /></div>
            <div className="flex flex-col gap-1.5"><Label htmlFor="g-cur">Saved so far</Label><Input id="g-cur" inputMode="decimal" value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} /></div>
          </div>
          <div className="flex flex-col gap-1.5"><Label htmlFor="g-date">Target date (optional)</Label><Input id="g-date" type="date" value={f.date} onChange={(e) => setF({ ...f, date: e.target.value })} /></div>
          {create.isError && <p role="alert" className="type-meta text-destructive">{create.error instanceof Error ? create.error.message : "Could not create it."}</p>}
          <DialogFooter><Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button><Button type="submit" disabled={bad || create.isPending}>{create.isPending ? "Saving…" : "Create goal"}</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Savings goals with progress and what keeps them on plan, then milestones. */
export function GoalsSection() {
  const goals = useQuery({ queryKey: ["goals"], queryFn: api.goals });
  const milestones = useQuery({ queryKey: ["milestones"], queryFn: api.milestones });
  const [adding, setAdding] = useState(false);
  const today = zurichDay(new Date());

  return (
    <section aria-labelledby="goals-h" className="flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <h2 id="goals-h" className="type-card-title">Goals</h2>
        <Button variant="outline" size="sm" onClick={() => setAdding(true)}><Plus data-icon="inline-start" aria-hidden="true" />New goal</Button>
      </div>
      <ReserveCard />
      {goals.isLoading ? (
        <LoadingBlock><CardSkeleton className="h-[160px]" figure /></LoadingBlock>
      ) : goals.isError || !goals.data ? (
        <ErrorState title="Goals could not be loaded" onRetry={() => goals.refetch()} />
      ) : goals.data.length === 0 ? (
        <EmptyState icon={Target} title="Add a goal to start saving towards it" action={<Button onClick={() => setAdding(true)}>New goal</Button>} />
      ) : (
        goals.data.map((g) => {
          const pctDone = goalPercent(g);
          const monthly = goalMonthly(g, today);
          const done = g.current_amount >= g.target_amount;
          return (
            <Card key={g.id}>
              <CardContent className="flex flex-col gap-3">
                <div className="flex items-center gap-3">
                  <IconChip icon={Target} />
                  <div className="flex min-w-0 flex-1 flex-col">
                    <h3 className="truncate text-[14px] font-semibold" translate="no">{g.name}</h3>
                    <span className="type-meta text-muted-foreground">{g.target_date ? `By ${fullDate(g.target_date)}` : "No end date"}</span>
                  </div>
                  {done ? <Badge variant="ok"><CheckCircle2 aria-hidden="true" />Reached</Badge> : <span className="text-[14px] font-semibold tabular-nums">{pctDone}%</span>}
                </div>
                <p className="tabular-nums"><span className="text-[17px] font-[640]">{amount(g.current_amount)}</span> <span className="text-[14px] text-muted-foreground">of {amount(g.target_amount)}</span></p>
                <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={Math.min(pctDone, 100)} aria-valuemin={0} aria-valuemax={100} aria-label={`${g.name} progress`}>
                  <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(pctDone, 100)}%` }} />
                </div>
                <p className="type-meta text-muted-foreground">
                  {done ? "Target reached." : monthly != null ? `CHF ${amount(monthly)} a month keeps you on plan. CHF ${amount(g.target_amount - g.current_amount)} to go.` : `CHF ${amount(g.target_amount - g.current_amount)} to go.`}
                </p>
              </CardContent>
            </Card>
          );
        })
      )}
      {(milestones.data?.length ?? 0) > 0 && (
        <Card>
          <CardContent className="flex flex-col gap-1">
            <h3 className="text-[14px] font-semibold">Milestones</h3>
            <ul className="flex flex-col">
              {milestones.data?.map((m) => (
                <li key={m.id} className="flex min-h-[48px] items-center gap-3 border-t border-border/60 py-2 first:border-t-0">
                  {m.achieved ? <CheckCircle2 className="size-4 text-gain" aria-hidden="true" /> : <Flag className="size-4 text-muted-foreground" aria-hidden="true" />}
                  <span className="flex min-w-0 flex-1 flex-col"><span className="text-[14px] font-semibold">{m.name}</span>{m.target_date && <span className="type-meta text-muted-foreground">{fullDate(m.target_date)}</span>}</span>
                  {m.target_net_worth != null && <span className="tabular-nums text-[14px]">{amount(m.target_net_worth)}</span>}
                  {m.achieved && <Badge variant="ok">Achieved</Badge>}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
      <NewGoal open={adding} onOpenChange={setAdding} />
    </section>
  );
}
