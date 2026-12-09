"use client";

import { useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { Lightbulb, Pencil, Plus, Sparkles, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CardSkeleton } from "@/components/fp/page-skeletons";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { StatusBadge } from "@/components/fp/status-badge";
import { toast } from "@/components/ui/toast";
import { api, screensApi } from "@/lib/api";
import Link from "next/link";
import { amount, amountInt } from "@/lib/format";
import { budgetBar, budgetPace, budgetState, monthLong, monthShort, monthlyEquivalent, recentMonths, suggest } from "@/lib/plan";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { useQueryFlag } from "@/hooks/use-query-flag";
import { PlanFromAverages } from "@/components/plan/plan-from-averages";
import { toneSlot } from "@/lib/tone";
import type { Budget } from "@/lib/types";
import { PiggyBank } from "lucide-react";

function BudgetBar({ spent, amountValue, state, marker }: { spent: number; amountValue: number; state: ReturnType<typeof budgetState>; marker?: number }) {
  const bar = budgetBar(spent, amountValue);
  const fill = state === "close" ? "var(--warning)" : "var(--primary)";
  return (
    <div className="relative h-2 w-full overflow-hidden rounded-full bg-muted" role="img" aria-label={`${Math.round((spent / (amountValue || 1)) * 100)} percent used${marker != null ? `, ${Math.round(marker * 100)} percent of the period gone` : ""}`}>
      <div
        className="bar-grow h-full rounded-full"
        style={{
          width: `${bar.fill * 100}%`,
          background:
            bar.overFrom == null
              ? fill
              : `linear-gradient(90deg, ${fill} ${bar.overFrom * 100}%, transparent ${bar.overFrom * 100}%), repeating-linear-gradient(45deg, var(--loss) 0 2.5px, transparent 2.5px 6px)`,
        }}
      />
      {marker != null && <span className="absolute inset-y-0 w-0.5 bg-foreground/70" style={{ left: `${marker * 100}%` }} aria-hidden="true" />}
    </div>
  );
}

/** The budget's amount as a button: tap it, type a new amount, Enter saves (the row changes at once). */
function AmountEdit({ b, onSave }: { b: Budget; onSave: (amount: number) => void }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const done = (save: boolean) => {
    const n = Number(text.replace(",", "."));
    setEditing(false);
    if (save && n > 0 && n !== b.amount) onSave(n);
  };
  if (editing) {
    return (
      <Input
        autoFocus
        inputMode="decimal"
        aria-label={`New amount for ${b.name}`}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onBlur={() => done(true)}
        onKeyDown={(e) => { if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); }}
        className="h-11 w-28 text-right tabular-nums md:h-8"
      />
    );
  }
  return (
    <button
      type="button"
      onClick={() => { setText(String(b.amount)); setEditing(true); }}
      aria-label={`Change the amount of ${b.name}, now ${amount(b.amount)}`}
      className="-my-3 inline-flex min-h-11 items-center rounded-md px-1 text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring md:-my-1.5 md:min-h-8"
    >
      of {amount(b.amount)}
    </button>
  );
}

function PlanEdit({ current, month, open, onOpenChange }: { current: number | null; month: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState(current ? String(current) : "");
  const save = useMutation({
    mutationFn: () => api.updateSettings({ monthly_spending_plan: String(Number(value.replace(",", "."))) }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["month-summary"] });
      onOpenChange(false);
    },
  });
  const bad = !(Number(value.replace(",", ".")) >= 0) || value.trim() === "";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Edit plan</DialogTitle>
          <DialogDescription>What you plan to spend each month, without fixed costs. {monthLong(month)} and later months use it.</DialogDescription>
        </DialogHeader>
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (!bad) save.mutate(); }}>
          <Label htmlFor="plan-amount">Monthly spending plan (CHF)</Label>
          <Input id="plan-amount" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} aria-invalid={bad && value !== ""} />
          {save.isError && <p role="alert" className="type-meta text-destructive">Could not save. Try again.</p>}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={bad || save.isPending}>{save.isPending ? "Saving…" : "Save changes"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** What the dialog opens with when a link (a suggestion on the averages page) fills it in. */
interface BudgetPrefill { name: string; amount: string; category_id: string }
const NO_PREFILL: BudgetPrefill = { name: "", amount: "", category_id: "" };

function NewBudget({ open, onOpenChange, prefill = NO_PREFILL }: { open: boolean; onOpenChange: (o: boolean) => void; prefill?: BudgetPrefill }) {
  const qc = useQueryClient();
  const cats = useQuery({ queryKey: ["categories", "colored"], queryFn: screensApi.coloredCategories });
  const [form, setForm] = useState({ ...prefill, period: "monthly" });
  const create = useMutation({
    mutationFn: () =>
      api.createBudget({
        name: form.name.trim(),
        amount: Number(form.amount.replace(",", ".")),
        category_id: form.category_id || undefined,
        period: form.period,
        start_date: new Date().toISOString().slice(0, 10),
      }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["budgets"] });
      setForm({ ...NO_PREFILL, period: "monthly" });
      onOpenChange(false);
    },
  });
  const bad = !form.name.trim() || !(Number(form.amount.replace(",", ".")) > 0);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New budget</DialogTitle>
          <DialogDescription>A budget follows the spending in one category, or all of it.</DialogDescription>
        </DialogHeader>
        <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (!bad) create.mutate(); }}>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="b-name">Name</Label>
            <Input id="b-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Groceries" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="b-amount">Amount (CHF)</Label>
              <Input id="b-amount" inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="b-period">Period</Label>
              <select id="b-period" value={form.period} onChange={(e) => setForm({ ...form, period: e.target.value })} className="h-[46px] rounded-lg border border-input bg-card px-3 text-base md:h-10 md:text-sm">
                <option value="weekly">Weekly</option>
                <option value="monthly">Monthly</option>
                <option value="yearly">Yearly</option>
              </select>
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="b-cat">Category</Label>
            <select id="b-cat" value={form.category_id} onChange={(e) => setForm({ ...form, category_id: e.target.value })} className="h-[46px] rounded-lg border border-input bg-card px-3 text-base md:h-10 md:text-sm">
              <option value="">All categories</option>
              {(cats.data ?? []).filter((c) => c.type === "expense").map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>
          {create.isError && <p role="alert" className="type-meta text-destructive">{create.error instanceof Error ? create.error.message : "Could not create it."}</p>}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" disabled={bad || create.isPending}>{create.isPending ? "Saving…" : "Create budget"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The monthly plan: spending plan, spent and left, one bar per budget with its status, fixed costs and one suggestion. */
export function BudgetsCard() {
  const qc = useQueryClient();
  const month = useQuery({ queryKey: ["month-summary"], queryFn: screensApi.monthSummary });
  const [picked, setPicked] = useState<string | null>(null);
  const runningMonth = (month.data?.month ?? new Date().toISOString().slice(0, 7));
  const shown = picked ?? runningMonth;
  const isRunning = shown === runningMonth;
  // the running month asks without a month so the key matches what other screens invalidate
  const budgets = useQuery({
    queryKey: isRunning ? ["budgets"] : ["budgets", shown],
    queryFn: () => screensApi.budgetsFor(isRunning ? undefined : shown),
    placeholderData: keepPreviousData,
  });
  const cats = useQuery({ queryKey: ["categories", "colored"], queryFn: screensApi.coloredCategories });
  const recurring = useQuery({ queryKey: ["recurring"], queryFn: api.recurring });
  const [editPlan, setEditPlan] = useState(false);
  const [adding, setAdding] = useState(false);
  const [planning, setPlanning] = useState(false);
  const reduced = useReducedMotion();
  const [dismissed, setDismissed] = useState(false);
  // /budgets?new=1&category=ID&name=...&amount=N opens the new-budget dialog already filled in.
  const [prefill, setPrefill] = useState<{ key: number; values: BudgetPrefill }>({ key: 0, values: NO_PREFILL });
  useQueryFlag("new", (sp) => {
    const amountText = sp.get("amount") ?? "";
    setPrefill((p) => ({
      key: p.key + 1,
      values: { name: sp.get("name") ?? "", amount: Number(amountText) > 0 ? amountText : "", category_id: sp.get("category") ?? "" },
    }));
    setAdding(true);
  });
  const move = useMutation({
    mutationFn: (t: { hotId: string; donorId: string; amount: number }) =>
      screensApi.moveBudget({ from_id: t.donorId, to_id: t.hotId, amount: t.amount }),
    onSettled: () => qc.invalidateQueries({ queryKey: ["budgets"] }),
  });
  // The budget leaves the list at once; a failure puts it back (the dialog stays open to say so).
  const del = useMutation({
    mutationFn: (id: string) => api.deleteBudget(id),
    onMutate: async (id: string) => {
      await qc.cancelQueries({ queryKey: ["budgets"] });
      const before = qc.getQueriesData<Budget[]>({ queryKey: ["budgets"] });
      qc.setQueriesData<Budget[]>({ queryKey: ["budgets"] }, (items) => (Array.isArray(items) ? items.filter((b) => b.id !== id) : items));
      return { before };
    },
    onError: (_e, _id, ctx) => {
      for (const [key, data] of ctx?.before ?? []) qc.setQueryData(key, data);
      toast.add({ title: "The budget was not deleted", description: "It is back in the list. Try again.", type: "error", timeout: 6000 });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["budgets"] }),
  });
  // Delete at once with an Undo that makes the same budget again.
  const removeWithUndo = (b: Budget) => {
    del.mutate(b.id, {
      onSuccess: () =>
        toast.add({
          title: `${b.name} budget deleted`,
          description: "Your transactions stay.",
          timeout: 7000,
          actionProps: {
            children: "Undo",
            onClick: () => {
              api.createBudget({ name: b.name, category_id: b.category_id ?? undefined, amount: b.amount, period: b.period, start_date: b.start_date, end_date: b.end_date ?? undefined })
                .then(() => qc.invalidateQueries({ queryKey: ["budgets"] }))
                .catch(() => toast.add({ title: "The budget was not restored", description: "Add it again with New budget.", type: "error" }));
            },
          },
        }),
    });
  };
  // A new amount shows at once; a failure puts the old one back.
  const reamount = useMutation({
    mutationFn: (t: { id: string; amount: number }) => screensApi.updateBudget(t.id, { amount: t.amount }),
    onMutate: async (t) => {
      await qc.cancelQueries({ queryKey: ["budgets"] });
      const before = qc.getQueriesData<Budget[]>({ queryKey: ["budgets"] });
      qc.setQueriesData<Budget[]>({ queryKey: ["budgets"] }, (items) => (Array.isArray(items) ? items.map((x) => (x.id === t.id ? { ...x, amount: t.amount } : x)) : items));
      return { before };
    },
    onError: (_e, _t, ctx) => {
      for (const [key, data] of ctx?.before ?? []) qc.setQueryData(key, data);
      toast.add({ title: "The amount was not changed", description: "The old amount is back. Try again.", type: "error", timeout: 6000 });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["budgets"] }),
  });

  if (budgets.isLoading) {
    return <LoadingBlock><CardSkeleton className="h-[420px]" rows={5} /></LoadingBlock>;
  }
  if (budgets.isError || !budgets.data) {
    return <ErrorState title="Budgets could not be loaded" onRetry={() => budgets.refetch()} />;
  }
  const list = budgets.data;
  const ms = month.data;
  const asOf = ms?.as_of ?? new Date().toISOString().slice(0, 10);
  const [y, m, d] = asOf.split("-").map(Number);
  const daysInMonth = new Date(y, m, 0).getDate();
  const tip = dismissed || !isRunning ? null : suggest(list, d, daysInMonth);
  // A projection is only fair for spending that is spread out. A category with a recurring payment
  // (rent, a subscription) has it land at one point, so it shows spent and left without a projection.
  const fixedCategories = new Set((recurring.data ?? []).filter((r) => r.active && r.category_id).map((r) => r.category_id));
  const pace = (b: Budget) => (isRunning && !(b.category_id && fixedCategories.has(b.category_id)) ? budgetPace(b.spent, b.amount, b.period, asOf) : null);
  const fixed = (recurring.data ?? []).filter((r) => r.active);
  const fixedTotal = fixed.reduce((s, r) => s + monthlyEquivalent(r.amount, String(r.frequency)), 0);
  const catColor = (id: string | null) => cats.data?.find((c) => c.id === id)?.color_index ?? null;
  const plan = ms?.monthly_plan ?? null;
  const spent = ms?.spent.total ?? 0;

  const planControls = (
    <>
      <SegmentedControl
        aria-label="Month"
        value={shown}
        onValueChange={(v) => setPicked(v === runningMonth ? null : v)}
        options={recentMonths(asOf, 3).map((m) => ({ value: m, label: monthShort(m) }))}
        size="sm"
      />
      <Button variant="outline" size="sm" onClick={() => setEditPlan(true)}><Pencil data-icon="inline-start" aria-hidden="true" />Edit plan</Button>
    </>
  );

  return (
    <div className="flex flex-col gap-4">
      <Card>
        <CardHeading
          icon={PiggyBank}
          kind="budget"
          title={`Plan for ${monthLong(shown)}`}
          action={<div className="hidden items-center gap-2 md:flex">{planControls}</div>}
        />
        <CardContent className="flex flex-col gap-5">
          <div className="flex flex-wrap items-center justify-between gap-2 md:hidden">{planControls}</div>
          {!isRunning ? (
            <p className="type-meta text-muted-foreground">{monthLong(shown)} as it ended: what each budget had spent by the last day of the month.</p>
          ) : plan == null ? (
            <p className="type-meta text-muted-foreground">Set a monthly plan to see what is left. Use Edit plan.</p>
          ) : (
            <div className="flex flex-wrap items-end gap-x-8 gap-y-3">
              <div className="flex flex-col gap-1"><span className="type-meta text-muted-foreground">Plan</span><Money value={plan} size="lg" /></div>
              <div className="flex flex-col gap-1"><span className="type-meta text-muted-foreground">Spent so far</span><Money value={spent} size="md" /></div>
              <div className="flex flex-col gap-1"><span className="type-meta text-muted-foreground">Left</span><Money value={plan - spent} size="md" tone={plan - spent < 0 ? "loss" : "foreground"} className={plan - spent >= 0 ? "text-accent-foreground" : undefined} /></div>
            </div>
          )}
          {list.length === 0 ? (
            <EmptyState icon={PiggyBank} title="Add a budget to follow a category" action={<Button onClick={() => setPlanning(true)}><Sparkles data-icon="inline-start" aria-hidden="true" />Plan from averages</Button>} secondaryAction={<Button variant="ghost" onClick={() => setAdding(true)}>New budget</Button>} />
          ) : (
            <ul className="flex flex-col">
              <AnimatePresence initial={false}>
              {list.map((b) => {
                const state = budgetState(b.spent, b.amount);
                return (
                  <motion.li
                    key={b.id}
                    layout={reduced ? false : "position"}
                    initial={reduced ? false : { opacity: 0 }}
                    animate={{ opacity: 1 }}
                    exit={reduced ? undefined : { opacity: 0, height: 0, paddingTop: 0, paddingBottom: 0 }}
                    transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
                    className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2.5 overflow-hidden border-t border-border/60 py-4 first:border-t-0 first:pt-1"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="tone-dot" data-tone={toneSlot(catColor(b.category_id) ?? -1)} aria-hidden="true" />
                      {b.category_id ? (
                        <Link href={`/transactions?category=${encodeURIComponent(b.category_id)}&month=${shown}`} className="truncate text-[14.5px] font-semibold hover:underline" translate="no" title={`Payments in ${monthLong(shown)}`}>{b.name}</Link>
                      ) : (
                        <span className="truncate text-[14.5px] font-semibold" translate="no">{b.name}</span>
                      )}
                    </div>
                    <div className="flex items-center gap-1">
                      <span className="flex items-center whitespace-nowrap tabular-nums text-[14px]"><span className="font-semibold">{amount(b.spent)}</span>&nbsp;<AmountEdit b={b} onSave={(n) => reamount.mutate({ id: b.id, amount: n })} /></span>
                      <Button variant="ghost" size="icon-sm" className="-mr-1.5 text-muted-foreground" aria-label={`Delete budget ${b.name}`} onClick={() => removeWithUndo(b)}><Trash2 aria-hidden="true" /></Button>
                    </div>
                    <div className="col-span-2"><BudgetBar spent={b.spent} amountValue={b.amount} state={state} marker={pace(b)?.elapsed} /></div>
                    <div className="col-span-2 flex items-center justify-between gap-3">
                      <StatusBadge status={state} />
                      <span className="type-meta tabular-nums text-muted-foreground">
                        {pace(b) && b.spent <= b.amount && <span className={pace(b)?.within ? "" : "text-loss"}>{`On pace for CHF ${amountInt(pace(b)?.projected ?? 0)}${pace(b)?.within ? "" : ", over"}, `}</span>}
                        {b.amount - b.spent >= 0 ? `${amount(b.amount - b.spent)} left` : `${amount(b.spent - b.amount)} over`}
                      </span>
                    </div>
                  </motion.li>
                );
              })}
              </AnimatePresence>
            </ul>
          )}
          <div className="flex items-start justify-between gap-3 border-t border-border/60 pt-3.5">
            <div className="flex flex-col">
              <span className="text-[14px] font-semibold">Fixed costs</span>
              <span className="type-meta text-muted-foreground">{fixed.slice(0, 3).map((r) => r.name).join(", ") || "None recorded"}. Tracked, not budgeted.</span>
            </div>
            <span className="text-[14.5px] font-[640] tabular-nums">{amount(fixedTotal)}</span>
          </div>
          {list.length > 0 && <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => setAdding(true)}><Plus data-icon="inline-start" aria-hidden="true" />New budget</Button>
            <Button variant="outline" size="sm" onClick={() => setPlanning(true)}><Sparkles data-icon="inline-start" aria-hidden="true" />Plan from averages</Button>
          </div>}
        </CardContent>
      </Card>
      {tip && (
        <Card>
          <CardContent className="flex items-start gap-3">
            <Lightbulb className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="flex flex-col gap-1">
              <p className="text-[14px] font-semibold">{tip.name} is at {Math.round(tip.used * 100)}% with {tip.daysLeft} days left</p>
              <p className="type-meta text-muted-foreground">
                {tip.donor
                  ? `Move CHF ${amount(tip.move)} from ${tip.donor.name}, which has CHF ${amount(tip.donor.remaining)} left, or keep the plan and let it run over.`
                  : "No other budget has room to give. Raise this budget or keep the plan and let it run over."}
              </p>
              <div className="flex flex-wrap gap-2">
                {tip.donor && (
                  <Button
                    size="sm"
                    disabled={move.isPending}
                    onClick={() => {
                      if (tip.donor) move.mutate({ hotId: tip.id, donorId: tip.donor.id, amount: tip.move });
                    }}
                  >
                    {move.isPending ? "Moving…" : `Move CHF ${amount(tip.move)} to ${tip.name}`}
                  </Button>
                )}
                <Button variant="ghost" size="sm" onClick={() => setDismissed(true)}>Keep the plan</Button>
              </div>
              {move.isError && <p role="alert" className="type-meta text-destructive">Could not move the amount. Try again.</p>}
            </div>
          </CardContent>
        </Card>
      )}
      {editPlan && <PlanEdit current={plan} month={ms?.month ?? asOf.slice(0, 7)} open onOpenChange={setEditPlan} />}
      <PlanFromAverages open={planning} onOpenChange={setPlanning} startDate={`${runningMonth}-01`} />
      <NewBudget key={prefill.key} open={adding} onOpenChange={setAdding} prefill={prefill.values} />
    </div>
  );
}
