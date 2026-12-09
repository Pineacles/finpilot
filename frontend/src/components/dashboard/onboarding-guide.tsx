"use client";

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check, FilePlus2, Landmark, PencilLine, PiggyBank, Rocket } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { Field, selectClass } from "@/components/settings/fields";
import { useOverviewQuery, useSettingsQuery } from "@/hooks/queries";
import { api } from "@/lib/api";
import { createAccount } from "@/lib/onboarding-api";
import { STEPS, STEP_LABEL, monthStart, nextStep, parseAmount, showGuide, type Step } from "@/lib/onboarding";

/** First-run guide above the Overview: add an account, bring in transactions, set a budget. It shows
 *  only to someone with no accounts, can be skipped at any step, and never returns once skipped or done. */
export function OnboardingGuide() {
  const qc = useQueryClient();
  const overview = useOverviewQuery();
  const settings = useSettingsQuery();
  const [started, setStarted] = useState(false);
  const [closed, setClosed] = useState(false);
  const [step, setStep] = useState<Step>("account");
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"bank" | "cash">("bank");
  const [balance, setBalance] = useState("");
  const [budget, setBudget] = useState("");
  const [error, setError] = useState<string | null>(null);

  const loaded = overview.isSuccess && settings.isSuccess;
  const count = overview.data?.accounts.length ?? 0;
  const dismissed = settings.data?.settings.onboarding_dismissed === "1";
  if (!showGuide({ loaded, accountCount: count, dismissed, started }) || closed) return null;
  if (!started && count === 0) queueMicrotask(() => setStarted(true));

  const finish = async (message?: string) => {
    setClosed(true);
    try {
      await api.updateSettings({ onboarding_dismissed: "1" });
      await qc.invalidateQueries({ queryKey: ["settings"] });
    } catch {
      /* the guide is closed for this visit either way */
    }
    if (message) toast.add({ title: message, type: "success", timeout: 4000 });
  };

  const advance = () => {
    setError(null);
    const n = nextStep(step);
    if (n) setStep(n);
    else void finish("You are set up");
  };

  const addAccount = async () => {
    setError(null);
    if (!name.trim()) { setError("Give the account a name."); return; }
    const parsed = parseAmount(balance, { allowNegative: true, allowEmpty: true });
    if (!parsed.ok) { setError(parsed.error); return; }
    setBusy(true);
    try {
      await createAccount({ name: name.trim(), kind, ...(parsed.value === null ? {} : { opening_balance: parsed.value.toFixed(2) }) });
      await qc.invalidateQueries();
      setStep("data");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The account could not be added.");
    } finally {
      setBusy(false);
    }
  };

  const createBudget = async () => {
    setError(null);
    const parsed = parseAmount(budget);
    if (!parsed.ok || parsed.value === null) { setError(parsed.ok ? "Enter an amount." : parsed.error); return; }
    setBusy(true);
    try {
      await api.createBudget({ name: "Monthly spending", amount: parsed.value, period: "monthly", start_date: monthStart(new Date().toLocaleDateString("sv-SE")) });
      await qc.invalidateQueries();
      await finish("Budget saved, you are set up");
    } catch (err) {
      setError(err instanceof Error ? err.message : "The budget could not be saved.");
    } finally {
      setBusy(false);
    }
  };

  const index = STEPS.indexOf(step);
  return (
    <Card className="enter" data-onboarding>
      <CardHeading
        icon={Rocket}
        kind="bank"
        title="Get started"
        description={`Step ${index + 1} of ${STEPS.length}: ${STEP_LABEL[step]}`}
        action={<Button variant="ghost" size="sm" onClick={() => void finish()}>Skip</Button>}
      />
      <CardContent className="flex flex-col gap-4">
        <ol className="flex gap-2" aria-label="Progress">
          {STEPS.map((s, i) => (
            <li key={s} className="flex flex-1 flex-col gap-1.5" aria-current={s === step ? "step" : undefined}>
              <span className={`h-1.5 rounded-full ${i < index ? "bg-primary" : i === index ? "bg-primary/60" : "bg-muted"}`} />
              <span className={`type-caption ${i === index ? "font-semibold text-foreground" : "text-muted-foreground"}`}>{i < index && <Check className="mr-1 inline size-3" aria-hidden="true" />}{STEP_LABEL[s]}</span>
            </li>
          ))}
        </ol>

        {step === "account" && (
          <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); void addAccount(); }}>
            <p className="type-meta text-muted-foreground">Start with the account you use most. You can add more, and cards or a depot, later.</p>
            <div className="grid gap-3 md:grid-cols-3">
              <Field label="Name">{(p) => <Input {...p} value={name} maxLength={100} placeholder="Everyday" onChange={(e) => setName(e.target.value)} />}</Field>
              <Field label="Type">
                {(p) => (
                  <select {...p} value={kind} onChange={(e) => setKind(e.target.value as "bank" | "cash")} className={selectClass}>
                    <option value="bank">Bank account</option>
                    <option value="cash">Cash</option>
                  </select>
                )}
              </Field>
              <Field label="Balance today" hint="Optional.">{(p) => <Input {...p} value={balance} inputMode="decimal" placeholder="0.00" onChange={(e) => setBalance(e.target.value)} />}</Field>
            </div>
            {error && <p role="alert" className="type-meta text-loss">{error}</p>}
            <div className="flex gap-2"><Button type="submit" disabled={busy}><Landmark className="size-4" aria-hidden="true" />Add account</Button></div>
          </form>
        )}

        {step === "data" && (
          <div className="flex flex-col gap-3">
            <p className="type-meta text-muted-foreground">Bring in what has happened so far, or add a first transaction by hand. Both are optional now.</p>
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" nativeButton={false} render={<Link href="/import" />}><FilePlus2 className="size-4" aria-hidden="true" />Import a statement</Button>
              <Button variant="outline" nativeButton={false} render={<Link href="/transactions?add=1" />}><PencilLine className="size-4" aria-hidden="true" />Add by hand</Button>
              <Button onClick={advance}>Continue</Button>
            </div>
          </div>
        )}

        {step === "budget" && (
          <form className="flex flex-col gap-3" onSubmit={(e) => { e.preventDefault(); void createBudget(); }}>
            <p className="type-meta text-muted-foreground">How much do you want to spend in a month? FinPilot compares your spending with it. You can split it by category later.</p>
            <div className="max-w-xs"><Field label="Monthly budget">{(p) => <Input {...p} value={budget} inputMode="decimal" placeholder="3000" onChange={(e) => setBudget(e.target.value)} />}</Field></div>
            {error && <p role="alert" className="type-meta text-loss">{error}</p>}
            <div className="flex gap-2">
              <Button type="submit" disabled={busy}><PiggyBank className="size-4" aria-hidden="true" />Save budget</Button>
              <Button type="button" variant="ghost" onClick={() => void finish("You are set up")}>Not now</Button>
            </div>
          </form>
        )}
      </CardContent>
    </Card>
  );
}
