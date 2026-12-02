"use client";

import { BudgetsCard } from "@/components/plan/budgets-card";
import { AffordSection } from "@/components/plan/afford-section";
import { GoalsSection } from "@/components/plan/goals-card";

/** Budgets and goals: the plan with its bars beside the goals (desktop). On the phone Budgets shows the plan and goals below it. */
export default function BudgetsPage() {
  return (
    <>
      <div className="stagger grid gap-4 lg:grid-cols-12 lg:items-start">
        <div className="lg:col-span-8"><BudgetsCard /></div>
        <div className="lg:col-span-4"><GoalsSection /></div>
      </div>
      <div className="mt-4"><AffordSection /></div>
    </>
  );
}
