"use client";

import { Suspense } from "react";
import { StatsScreen } from "@/components/plan/stats-screen";
import { StatsSkeleton } from "@/components/fp/page-skeletons";

export default function StatsPage() {
  return (
    <Suspense fallback={<StatsSkeleton />}>
      <StatsScreen />
    </Suspense>
  );
}
