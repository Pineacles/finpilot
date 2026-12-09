"use client";

import Link from "next/link";
import { AlertTriangle, CalendarClock, CalendarRange } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { ChangePill } from "@/components/fp/change-pill";
import { EmptyState } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { useWeeklyRecap } from "@/hooks/use-weekly-recap";
import { amount, dayMonth, fullDate } from "@/lib/format";
import { budgetBarPct, unusualReason, weekLabel, weekVerdict } from "@/lib/weekly-recap";

/** Last week in one card: spending against the week before and the budget, the categories that took
 *  most, unusual payments and what is due in the next seven days. */
export function WeeklyRecapWidget() {
  const query = useWeeklyRecap();
  const r = query.data;
  return (
    <Card className="h-full">
      <CardHeading
        icon={CalendarRange}
        kind="budget"
        title="Last week"
        description={r ? weekLabel(r.week_start, r.week_end, dayMonth) : undefined}
      />
      <CardContent className="flex flex-col gap-5">
        {query.isError && !r ? (
          <ErrorState title="The weekly recap could not be loaded" onRetry={() => query.refetch()} />
        ) : !r ? (
          <LoadingBlock><Skeleton className="h-24 w-full" /><Skeleton className="mt-3 h-24 w-full" /></LoadingBlock>
        ) : r.empty ? (
          <EmptyState icon={CalendarRange} title="Nothing spent last week" description="The recap appears once a full week has spending in it." className="border-0 p-2" />
        ) : (
          <>
            <div className="flex flex-wrap items-end gap-x-6 gap-y-2">
              <div className="flex flex-col">
                <span className="type-meta text-muted-foreground">Spent</span>
                <Money value={r.spent} size="lg" currency={r.currency} />
              </div>
              <div className="flex flex-col items-start gap-1 pb-1">
                <ChangePill amount={r.change} invert suffix="vs the week before" />
                <span className="type-meta text-muted-foreground">{weekVerdict(r)}</span>
              </div>
            </div>

            {r.budget && (
              <div className="flex flex-col gap-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="type-meta text-muted-foreground">Weekly share of your budget, {amount(r.budget.weekly_share)}</span>
                  <span className={`type-meta font-semibold tabular-nums ${r.budget.over ? "text-loss" : "text-foreground"}`}>{r.budget.used_pct.toFixed(0)}%{r.budget.over ? ", over" : ""}</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-muted" role="img" aria-label={`${r.budget.used_pct.toFixed(0)} percent of the weekly share of the budget used`}>
                  <div className={`h-full rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none ${r.budget.over ? "bg-loss" : "bg-primary"}`} style={{ width: `${budgetBarPct(r.budget)}%` }} />
                </div>
              </div>
            )}

            <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
              <section aria-label="Top categories" className="flex min-w-0 flex-col gap-1">
                <h3 className="type-meta font-semibold text-muted-foreground">Where it went</h3>
                {r.top_categories.length === 0 ? <p className="type-meta text-muted-foreground">No spending by category.</p> : (
                  <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
                    {r.top_categories.map((c) => (
                      <li key={c.category_id ?? "none"} className="flex min-h-11 items-center gap-3 py-1.5">
                        <span className="min-w-0 flex-1 truncate text-[14px] font-medium">
                          {c.category_id ? <Link href={`/categories/${c.category_id}`} className="hover:underline">{c.name}</Link> : c.name}
                        </span>
                        <span className={`type-caption tabular-nums ${c.change > 0 ? "text-loss" : c.change < 0 ? "text-gain" : "text-muted-foreground"}`}>{c.change === 0 ? "same" : `${c.change > 0 ? "+" : "−"}${amount(Math.abs(c.change))}`}</span>
                        <Money value={c.spent} size="row" />
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section aria-label="Coming up" className="flex min-w-0 flex-col gap-1">
                <h3 className="type-meta font-semibold text-muted-foreground">Due in the next {r.upcoming_days} days</h3>
                {r.upcoming.length === 0 ? <p className="type-meta text-muted-foreground">Nothing due.</p> : (
                  <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
                    {r.upcoming.map((u, i) => (
                      <li key={`${u.date}-${u.label}-${i}`} className="flex min-h-11 items-center gap-3 py-1.5">
                        <CalendarClock className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="truncate text-[14px] font-medium" translate="no">{u.label}</span>
                          <span className="type-caption text-muted-foreground">{fullDate(u.date)}</span>
                        </span>
                        <Money value={u.amount} size="row" />
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>

            {r.unusual.length > 0 && (
              <section aria-label="Unusual payments" className="flex flex-col gap-1">
                <h3 className="type-meta font-semibold text-muted-foreground">Worth a look</h3>
                <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
                  {r.unusual.map((u) => (
                    <li key={u.transaction_id} className="flex min-h-11 items-center gap-3 py-1.5">
                      <AlertTriangle className="size-4 shrink-0 text-warning" aria-hidden="true" />
                      <span className="flex min-w-0 flex-1 flex-col">
                        <span className="truncate text-[14px] font-medium" translate="no">{u.merchant}</span>
                        <span className="type-caption text-muted-foreground">{dayMonth(u.date)}, {unusualReason(u.reason)}{u.category_name ? `, ${u.category_name}` : ""}</span>
                      </span>
                      <Money value={u.amount} size="row" />
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
