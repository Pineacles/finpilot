"use client";

import { useEffect, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Car, CheckCircle2, Pencil, Plus, TriangleAlert, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CardHeading } from "@/components/fp/card-heading";
import { Money } from "@/components/fp/money";
import { screensApi } from "@/lib/api";
import { amount, pctPoints } from "@/lib/format";
import { EMPTY_LOAN_FORM, creditCheckSentence, formToInputs, inputsToForm, type LoanForm } from "@/lib/loan";
import type { LoanBaseline, LoanResult, LoanScenario } from "@/lib/finance-types";

function Field({ id, label, value, onChange, placeholder, inputMode = "decimal", hint }: {
  id: string; label: string; value: string; onChange: (v: string) => void; placeholder?: string; inputMode?: "decimal" | "numeric" | "text"; hint?: string;
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} inputMode={inputMode} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      {hint && <span className="type-caption text-muted-foreground">{hint}</span>}
    </div>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-t border-border/60 py-2 first:border-t-0">
      <span className="type-meta text-muted-foreground">{label}</span>
      <span className="text-[14px] font-semibold tabular-nums">{children}</span>
    </div>
  );
}

function ResultPanel({ r }: { r: LoanResult }) {
  const rate = (v: number | null) => (v === null ? "n/a" : pctPoints(v));
  return (
    <div className="flex flex-col gap-3" aria-live="polite">
      <div className="grid grid-cols-2 gap-4">
        <div className="flex flex-col gap-1">
          <span className="type-meta text-muted-foreground">Monthly instalment</span>
          <Money value={r.instalment} size="md" currency="CHF" />
        </div>
        <div className="flex flex-col gap-1">
          <span className="type-meta text-muted-foreground">Total car cost a month</span>
          <Money value={r.total_monthly} size="md" currency="CHF" />
        </div>
      </div>
      <div className="flex flex-col">
        <Row label="Financed">{amount(r.financed)}</Row>
        <Row label="Total interest">{amount(r.total_interest)}</Row>
        <Row label="Running costs a month">{amount(r.running_monthly)}</Row>
        <Row label="Left each month, now">{amount(r.free_before)}</Row>
        <Row label="Left each month, with the car">
          <span className={r.free_after < 0 ? "text-loss" : undefined}>{amount(r.free_after)}</span>
        </Row>
        <Row label="Savings rate, now / with the car">
          {rate(r.savings_rate_before)} / {rate(r.savings_rate_after)}
        </Row>
        <Row label="Cash after the down payment">{amount(r.cash_after_down_payment)}</Row>
      </div>
      <div className="flex flex-col gap-1.5 rounded-2xl border border-border p-3.5">
        <div className="flex items-center gap-2">
          <span className="text-[14px] font-semibold">Credit check</span>
          {r.needed_capacity <= 0 ? null : r.credit_check_passes ? (
            <Badge variant="ok"><CheckCircle2 aria-hidden="true" />Passes</Badge>
          ) : (
            <Badge variant="warn"><TriangleAlert aria-hidden="true" />Does not pass</Badge>
          )}
        </div>
        <p className="type-meta">{creditCheckSentence(r, amount)}</p>
        <p className="type-caption text-muted-foreground">An approximation of the Swiss consumer-credit rule, not the bank&apos;s decision.</p>
      </div>
      <p className="type-caption text-muted-foreground">
        Worked out with a net salary of {amount(r.net_salary)} and spending of {amount(r.spending)} a month.
      </p>
    </div>
  );
}

function Editor({ baseline, initial, editingId, onClose }: { baseline: LoanBaseline | undefined; initial: LoanForm; editingId?: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState<LoanForm>(initial);
  const set = (k: keyof LoanForm) => (v: string) => setF((p) => ({ ...p, [k]: v }));
  const inputs = formToInputs(f);
  const [debounced, setDebounced] = useState(inputs);
  const key = JSON.stringify(inputs);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(inputs), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const calc = useQuery({
    queryKey: ["loan-calc", JSON.stringify(debounced)],
    queryFn: () => screensApi.loanCalc(debounced!),
    enabled: debounced !== null,
    placeholderData: keepPreviousData,
  });
  const save = useMutation({
    mutationFn: () => screensApi.saveLoan({ ...inputs!, name: f.name.trim() || "Scenario" }, editingId),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["loans"] });
      onClose();
    },
  });
  const live = (n: number | undefined) => (n === undefined ? undefined : amount(n));
  return (
    <CardContent className="grid grid-cols-1 gap-6 md:grid-cols-2">
      <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); if (inputs) save.mutate(); }}>
        <Field id="l-name" label="Name" value={f.name} onChange={set("name")} placeholder="Kia Stinger" inputMode="text" />
        <div className="grid grid-cols-2 gap-3">
          <Field id="l-price" label="Price (CHF)" value={f.price} onChange={set("price")} />
          <Field id="l-down" label="Down payment" value={f.down} onChange={set("down")} />
          <Field id="l-rate" label="Interest % a year" value={f.rate} onChange={set("rate")} />
          <Field id="l-term" label="Term (months)" value={f.term} onChange={set("term")} inputMode="numeric" />
          <Field id="l-ins" label="Insurance a month" value={f.insurance} onChange={set("insurance")} />
          <Field id="l-fuel" label="Fuel a month" value={f.fuel} onChange={set("fuel")} />
          <Field id="l-tax" label="Tax a year" value={f.tax} onChange={set("tax")} />
          <Field id="l-mnt" label="Maintenance a month" value={f.maintenance} onChange={set("maintenance")} />
        </div>
        <Field id="l-cur" label="Current car cost a month (optional)" value={f.current} onChange={set("current")} hint="What the car it replaces costs; taken out of today's spending." />
        <div className="grid grid-cols-2 gap-3">
          <Field id="l-sal" label="Net salary a month" value={f.salary} onChange={set("salary")} placeholder={live(baseline?.net_salary)} hint="Empty uses your last 6 months." />
          <Field id="l-spend" label="Spending a month" value={f.spending} onChange={set("spending")} placeholder={live(baseline?.spending)} hint="Empty uses your last 6 months." />
        </div>
        {baseline && <p className="type-caption text-muted-foreground">Cash on your bank accounts: {amount(baseline.cash)}.</p>}
        {save.isError && <p role="alert" className="type-meta text-destructive">{save.error instanceof Error ? save.error.message : "Could not save."}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>Close</Button>
          <Button type="submit" disabled={!inputs || save.isPending}>{save.isPending ? "Saving…" : editingId ? "Save changes" : "Save scenario"}</Button>
        </div>
      </form>
      <div>
        {calc.data ? <ResultPanel r={calc.data} /> : <p className="type-meta text-muted-foreground">Enter a price and a term to see what it would cost.</p>}
        {calc.isError && <p role="alert" className="type-meta text-destructive">The figures could not be worked out.</p>}
      </div>
    </CardContent>
  );
}

/** "Can I afford it?": saved loan scenarios, worked out against the owner's own salary, spending and cash. */
export function AffordSection() {
  const qc = useQueryClient();
  const baseline = useQuery({ queryKey: ["loan-baseline"], queryFn: screensApi.loanBaseline });
  const loans = useQuery({ queryKey: ["loans"], queryFn: screensApi.loans });
  const [editor, setEditor] = useState<{ id?: string; form: LoanForm } | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) => screensApi.deleteLoan(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["loans"] }),
  });
  function edit(s: LoanScenario) {
    setEditor({ id: s.id, form: inputsToForm(s.name, s) });
  }
  return (
    <Card>
      <CardHeading
        icon={Car}
        kind="budget"
        title="Can I afford it?"
        action={
          !editor && (
            <Button variant="outline" size="sm" onClick={() => setEditor({ form: EMPTY_LOAN_FORM })}>
              <Plus data-icon="inline-start" aria-hidden="true" />New scenario
            </Button>
          )
        }
      />
      {editor && <Editor key={editor.id ?? "new"} baseline={baseline.data} initial={editor.form} editingId={editor.id} onClose={() => setEditor(null)} />}
      {!editor && (
        <CardContent className="flex flex-col">
          {loans.data?.length ? (
            <ul className="flex flex-col">
              {loans.data.map((s) => (
                <li key={s.id} className="flex min-h-[56px] items-center gap-3 border-t border-border/60 py-2 first:border-t-0">
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate text-[14px] font-semibold" translate="no">{s.name}</span>
                    <span className="type-meta text-muted-foreground">
                      {amount(s.result.total_monthly)} a month, {amount(s.result.free_after)} left
                    </span>
                  </span>
                  {s.result.needed_capacity > 0 && (s.result.credit_check_passes ? <Badge variant="ok">Check passes</Badge> : <Badge variant="warn">Check fails</Badge>)}
                  <Button variant="ghost" size="icon" aria-label={`Edit ${s.name}`} onClick={() => edit(s)}><Pencil aria-hidden="true" /></Button>
                  <Button variant="ghost" size="icon" aria-label={`Delete ${s.name}`} disabled={remove.isPending} onClick={() => remove.mutate(s.id)}><Trash2 aria-hidden="true" /></Button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="type-meta text-muted-foreground">Try a car or another loan against your real salary, spending and cash before you commit.</p>
          )}
        </CardContent>
      )}
    </Card>
  );
}
