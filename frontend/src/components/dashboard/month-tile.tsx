"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { screensApi } from "@/lib/api";
import { CalendarDays } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { ErrorState } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { paceBar } from "@/lib/dashboard";
import { amount, dayMonth } from "@/lib/format";
import { useMonthSummaryQuery } from "@/hooks/use-screen-data";

const monthName = new Intl.DateTimeFormat("en-CH", { month: "long", timeZone: "UTC" });

function Figure({ label, hint, children }: { label: string; hint?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="flex min-w-0 flex-col">
        <span className="type-meta text-foreground">{label}</span>
        {hint && <span className="type-caption text-muted-foreground">{hint}</span>}
      </div>
      {children}
    </div>
  );
}

/** "November so far": spent including pending, the card bill owed and what is safe to spend until payday. */
export function MonthTile() {
  const q = useMonthSummaryQuery();
  // Shared with the spending card (same query key): last month's total for scale.
  const spending = useQuery({ queryKey: ["spending-by-month", 2], queryFn: () => screensApi.spendingByMonth(2, "category") });
  const prev = spending.data && spending.data.months.length > 1 ? spending.data.months[spending.data.months.length - 2] : undefined;
  const s = q.data;
  const owed = s ? s.cards.reduce((sum, c) => sum + c.owed, 0) : 0;
  const month = s ? monthName.format(new Date(`${s.month}-15T12:00:00Z`)) : "";
  const periodSpent = s?.spent_period?.total ?? s?.spent.total ?? 0;
  const pace = s ? paceBar(periodSpent, s.still_due?.total ?? 0, s.monthly_plan) : { spent: 0, due: 0 };
  const setup = s?.needs_setup ?? [];

  return (
    <Card className="h-full">
      <CardHeading
        icon={CalendarDays}
        kind="bank"
        title={s ? `${month} so far` : "This month so far"}
        action={s ? (
          <span className="flex items-center gap-3">
            {s.days_to_payday != null && <span className="type-meta text-muted-foreground">{s.days_to_payday === 0 ? "Payday today" : `${s.days_to_payday} ${s.days_to_payday === 1 ? "day" : "days"} to payday`}</span>}
            <Link href={`/stats?month=${s.month}&period=3`} className="type-meta -my-3 inline-flex min-h-11 items-center font-semibold text-primary underline-offset-2 hover:underline">Details</Link>
          </span>
        ) : undefined}
      />
      <CardContent className="flex flex-1 flex-col gap-4">
        {q.isError ? (
          <ErrorState title="The month could not be loaded" onRetry={() => q.refetch()} />
        ) : !s ? (
          <div role="status" aria-busy="true" className="flex flex-col gap-4">
            <span className="sr-only">Loading…</span>
            {/* The shapes of what replaces them (the spent block, three figures, the pace bar), so the card
                is about as tall before the data as after. */}
            <Skeleton className="h-[76px] w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-[34px] w-full" />
          </div>
        ) : (
          <>
            <div className="flex flex-col gap-1">
              <span className="type-meta text-muted-foreground">Spent in {month}</span>
              <Money value={s.spent.total} size="lg" />
              {s.spent.pending > 0 && <span className="type-caption text-muted-foreground">{amount(s.spent.pending)} of it still pending</span>}
              <CardGapNote month={s.month} />
              {prev && <span className="type-meta text-muted-foreground">{monthName.format(new Date(`${prev.month}-15T12:00:00Z`))} came to <span className="font-semibold tabular-nums text-foreground">{amount(prev.total)}</span></span>}
            </div>
            {s.period_start && s.spent_period ? (
              <Figure label={`Spent since payday ${dayMonth(s.period_start)}`} hint={s.monthly_plan ? `Safe to spend is the plan minus this and what is still due` : undefined}>
                <Money value={s.spent_period.total} size="sm" />
              </Figure>
            ) : null}
            {owed > 0 && (
              <Figure label="Card bill owed" hint="Paid from your bank, a transfer">
                <Money value={owed} size="sm" />
              </Figure>
            )}
            {setup.length === 0 && s.safe_to_spend !== null ? (
              <Figure label="Safe to spend" hint={s.next_payday ? `Until payday ${dayMonth(s.next_payday)}` : undefined}>
                <Money value={s.safe_to_spend} size="md" tone={s.safe_to_spend < 0 ? "loss" : "foreground"} className={s.safe_to_spend >= 0 ? "text-primary" : undefined} />
              </Figure>
            ) : (
              <div className="mt-auto rounded-xl bg-muted p-3 type-meta text-muted-foreground">
                Set your payday{setup.includes("monthly_spending_plan") ? " and monthly spending plan" : ""} to see what is safe to spend.{" "}
                <Link href="/settings#planning" className="font-semibold text-primary underline underline-offset-2">Open planning settings</Link>
              </div>
            )}
            {s.monthly_plan ? (
              <div className="flex flex-col gap-1.5">
                <div className="flex h-2.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={`Spent ${Math.round(pace.spent * 100)}% of the plan, still due ${Math.round(pace.due * 100)}%`}>
                  <span className="bg-primary" style={{ width: `${pace.spent * 100}%` }} />
                  <span className="hatched" style={{ width: `${pace.due * 100}%`, ["--hatch" as string]: "var(--primary)" }} />
                </div>
                <div className="flex justify-between gap-2 type-caption text-muted-foreground">
                  <span className="flex items-center gap-1.5"><span className="size-2 rounded-[2px] bg-primary" aria-hidden="true" />Spent</span>
                  {s.still_due && <span className="flex items-center gap-1.5"><span className="hatched size-2 rounded-[2px]" aria-hidden="true" />Still due <span className="tabular-nums">{amount(s.still_due.total)}</span></span>}
                  <span>Plan <span className="tabular-nums">{amount(s.monthly_plan)}</span></span>
                </div>
              </div>
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}
