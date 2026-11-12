"use client";

import { usePathname, useRouter } from "next/navigation";
import { SegmentedControl } from "@/components/fp/segmented-control";

type Seg = "/budgets" | "/goals" | "/stats";

/** Phone only: Plan holds Budgets, Goals and Statistics in one segmented control. */
export function PlanTabs() {
  const pathname = usePathname();
  const router = useRouter();
  return (
    <div className="mb-4 md:hidden">
      <SegmentedControl<Seg>
        aria-label="Plan section"
        value={(["/budgets", "/goals", "/stats"].includes(pathname) ? pathname : "/budgets") as Seg}
        onValueChange={(v) => router.push(v)}
        options={[
          { value: "/budgets", label: "Budgets" },
          { value: "/goals", label: "Goals" },
          { value: "/stats", label: "Statistics" },
        ]}
        className="w-full [&>*]:flex-1"
      />
    </div>
  );
}
