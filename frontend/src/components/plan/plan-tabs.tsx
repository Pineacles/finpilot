"use client";

import { setNavTarget, useNavTarget } from "@/hooks/use-nav-target";

import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { prefetchRoute } from "@/hooks/prefetch";
import { SegmentedControl } from "@/components/fp/segmented-control";

type Seg = "/budgets" | "/goals" | "/stats";

/** Phone only: Plan holds Budgets, Goals and Statistics in one segmented control. */
export function PlanTabs() {
  const pathname = useNavTarget();
  const router = useRouter();
  const qc = useQueryClient();
  if (!["/budgets", "/goals", "/stats"].includes(pathname)) return null;
  return (
    <div className="mb-4 md:hidden">
      <SegmentedControl<Seg>
        aria-label="Plan section"
        value={(["/budgets", "/goals", "/stats"].includes(pathname) ? pathname : "/budgets") as Seg}
        onValueChange={(v) => { setNavTarget(v); router.push(v); }}
        options={[
          { value: "/budgets", label: "Budgets" },
          { value: "/goals", label: "Goals" },
          { value: "/stats", label: "Statistics" },
        ]}
        onIntent={(v) => prefetchRoute(qc, v)}
        className="w-full [&>*]:flex-1"
      />
    </div>
  );
}
