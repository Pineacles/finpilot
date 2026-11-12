"use client";

import { BudgetsCard } from "@/components/plan/budgets-card";
import { GoalsSection } from "@/components/plan/goals-card";
import { PlanTabs } from "@/components/plan/plan-tabs";

/** The goals route: the same screen as Budgets on desktop; on the phone only the goals. */
export default function GoalsPage() {
  return (
    <>
      <PlanTabs />
      <div className="grid gap-4 lg:grid-cols-12 lg:items-start">
        <div className="hidden lg:col-span-8 lg:block"><BudgetsCard /></div>
        <div className="lg:col-span-4"><GoalsSection /></div>
      </div>
    </>
  );
}
