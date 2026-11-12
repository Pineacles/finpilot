"use client";

import { CalendarClock } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, SettingsCard } from "@/components/settings/fields";
import { useSettingsForm } from "@/components/settings/use-settings-form";
import { planningErrors } from "@/lib/settings-logic";

const KEYS = ["payday", "monthly_spending_plan"] as const;

export function PlanningSection() {
  const f = useSettingsForm(KEYS, "Planning saved");
  const payday = f.value("payday");
  const plan = f.value("monthly_spending_plan");
  const errors = planningErrors(payday, plan);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (errors.payday || errors.plan) return;
    f.set("monthly_spending_plan", plan.trim().replace(",", "."));
    void f.save();
  };

  return (
    <SettingsCard
      id="planning"
      icon={CalendarClock}
      title="Planning"
      description="Your payday starts the month on the overview, and the plan is what you intend to spend in it."
    >
      {f.failed ? (
        <ErrorState title="Planning settings could not be loaded" message="Reload the page to try again." onRetry={() => void f.query.refetch()} />
      ) : f.loading ? (
        <LoadingBlock>
          <div className="grid gap-4 sm:grid-cols-2"><Skeleton className="h-16" /><Skeleton className="h-16" /></div>
        </LoadingBlock>
      ) : (
        <form onSubmit={submit} className="flex flex-col gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Payday" hint="Day of the month your salary arrives (1 to 31)." error={errors.payday}>
              {(p) => <Input {...p} inputMode="numeric" maxLength={2} value={payday} onChange={(e) => f.set("payday", e.target.value)} placeholder="25" />}
            </Field>
            <Field label="Monthly spending plan (CHF)" hint="Leave empty to plan without a limit." error={errors.plan}>
              {(p) => <Input {...p} inputMode="decimal" value={plan} onChange={(e) => f.set("monthly_spending_plan", e.target.value)} placeholder="2200" />}
            </Field>
          </div>
          <div>
            <Button type="submit" disabled={!f.dirty || f.saving || !!errors.payday || !!errors.plan}>
              {f.saving ? "Saving…" : "Save planning"}
            </Button>
          </div>
        </form>
      )}
    </SettingsCard>
  );
}
