import { BudgetsSkeleton } from "@/components/fp/page-skeletons";

export default function Loading() {
  return <BudgetsSkeleton delay={0} goalsOnly />;
}
