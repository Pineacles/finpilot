"use client";

import { Suspense } from "react";
import { BudgetsCard } from "@/components/plan/budgets-card";
import { GoalsSection } from "@/components/plan/goals-card";

/** The goals route: the same screen as Budgets on desktop; on the phone only the goals. */
export default function GoalsPage() {
  return (
    <>
      <div className="stagger grid grid-cols-1 gap-4 lg:grid-cols-12 lg:items-start">
        <div className="hidden min-w-0 lg:col-span-8 lg:block"><Suspense fallback={null}><BudgetsCard /></Suspense></div>
        <div className="min-w-0 lg:col-span-4"><GoalsSection /></div>
      </div>
    </>
  );
}
