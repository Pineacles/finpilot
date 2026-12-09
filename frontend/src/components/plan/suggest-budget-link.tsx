"use client";

import Link from "next/link";
import { Plus } from "lucide-react";
import { suggestBudgetHref } from "@/lib/category-averages";
import { amountInt } from "@/lib/format";
import { cn } from "@/lib/utils";

/** "Suggested 600" as a small action: opens the new-budget dialog on Budgets with the category and the
 *  amount already filled in. */
export function SuggestBudgetLink({ categoryId, name, amount, className }: { categoryId: string | null; name: string; amount: number; className?: string }) {
  if (!categoryId) return <span className={cn("type-caption italic text-muted-foreground", className)}>Suggested {amountInt(amount)}</span>;
  return (
    <Link
      href={suggestBudgetHref(categoryId, name, amount)}
      title={`Create a budget for ${name} with this amount`}
      className={cn(
        "type-caption inline-flex min-h-7 items-center gap-1 rounded-full border border-border bg-card px-2.5 font-semibold tabular-nums text-foreground outline-none transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring",
        className,
      )}
    >
      <Plus className="size-3" aria-hidden="true" />
      Suggested {amountInt(amount)}
    </Link>
  );
}
