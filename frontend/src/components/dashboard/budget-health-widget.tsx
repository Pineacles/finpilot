"use client";

import Link from "next/link";
import { PieChart } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { CardHeading, ToneDot } from "@/components/fp/card-heading";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { StatusBadge } from "@/components/fp/status-badge";
import { Button } from "@/components/ui/button";
import { budgetStatus } from "@/lib/dashboard";
import { amount } from "@/lib/format";
import { toneSlot } from "@/lib/tone";
import { useBudgetsQuery, useToneCategoriesQuery } from "@/hooks/use-screen-data";

const monthName = new Intl.DateTimeFormat("en-CH", { month: "long", timeZone: "Europe/Zurich" });

/** Budgets with a category dot, a status word and an accent bar. */
export function BudgetHealthWidget() {
  const budgets = useBudgetsQuery();
  const categories = useToneCategoriesQuery();
  const tone = new Map((categories.data ?? []).map((c) => [c.id, c.color_index]));
  const list = (budgets.data ?? []).slice(0, 5);

  return (
    <Card className="h-full">
      <CardHeading
        icon={PieChart}
        kind="budget"
        title="Budgets"
        action={<span className="type-meta text-muted-foreground">{monthName.format(new Date())}</span>}
      />
      <CardContent>
        {budgets.isError ? (
          <ErrorState title="Budgets could not be loaded" onRetry={() => budgets.refetch()} />
        ) : budgets.isLoading ? (
          <LoadingBlock><SkeletonRows count={3} /></LoadingBlock>
        ) : list.length === 0 ? (
          <EmptyState
            icon={PieChart}
            title="No budgets yet. Set one to see how the month is going."
            action={<Button variant="outline" nativeButton={false} render={<Link href="/budgets" />}>Create a budget</Button>}
            className="border-0 p-2"
          />
        ) : (
          <ul className="flex flex-col gap-4">
            {list.map((b) => {
              const status = budgetStatus(b.spent, b.amount);
              const used = b.amount > 0 ? Math.min(1, b.spent / b.amount) : 0;
              const idx = b.category_id ? tone.get(b.category_id) : null;
              return (
                <li key={b.id} className="flex flex-col gap-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex min-w-0 items-center gap-2">
                      <ToneDot tone={toneSlot(idx ?? -1)} />
                      {b.category_id ? (
                        <Link href={`/transactions?category=${encodeURIComponent(b.category_id)}&month=${new Date().toISOString().slice(0, 7)}`} className="truncate text-[14px] font-semibold hover:underline" translate="no" title="This month's payments">{b.name}</Link>
                      ) : (
                        <span className="truncate text-[14px] font-semibold" translate="no">{b.name}</span>
                      )}
                      <StatusBadge status={status} className="h-5 shrink-0" />
                    </span>
                    <span className="shrink-0 type-meta text-muted-foreground">
                      <Money value={b.spent} size="body" className="text-[13px]" /> of {amount(b.amount)}
                    </span>
                  </div>
                  <div
                    className="relative h-2 overflow-hidden rounded-full bg-muted"
                    role="progressbar"
                    aria-label={`${b.name} budget used`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Math.round(used * 100)}
                  >
                    <span className="absolute inset-y-0 left-0 rounded-full bg-primary" style={{ width: `${used * 100}%` }} />
                    {status === "over" && <span className="hatched absolute inset-y-0 right-0 w-[14%] rounded-r-full" style={{ ["--hatch" as string]: "var(--loss)" }} />}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
