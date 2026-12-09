"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Receipt } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { ErrorState } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { screensApi } from "@/lib/api";
import { spendingHref, spendingRows } from "@/lib/dashboard";
import { categoryHref } from "@/lib/category-averages";
import { amount } from "@/lib/format";
import { monthLong, monthShort } from "@/lib/plan";
import { toneSlot, toneVar } from "@/lib/tone";

/** "What am I paying for": this month's spending by category, each bar beside last month's, every
 *  row opening Activity on that category. Transfers, card bills and trips are left out (the API's
 *  spending rules, the same as Statistics). */
export function SpendingWidget() {
  const q = useQuery({ queryKey: ["spending-by-month", 2], queryFn: () => screensApi.spendingByMonth(2, "category") });
  const months = q.data?.months ?? [];
  const current = months[months.length - 1];
  const previous = months.length > 1 ? months[months.length - 2] : undefined;
  const s = spendingRows(current, previous, 6);
  const name = current ? monthLong(current.month) : "This month";
  const prevShort = previous ? monthShort(previous.month) : "";
  const scale = Math.max(1, s.max);

  return (
    <Card className="h-full">
      <CardHeading
        icon={Receipt}
        kind="bank"
        title={current?.running ? `What ${name} cost so far` : `What ${name} cost`}
        action={
          current ? (
            <span className="flex flex-col items-end leading-tight">
              <Money value={s.total} size="sm" />
              {previous && <span className="type-caption tabular-nums text-muted-foreground">{prevShort} {amount(s.previousTotal)}</span>}
            </span>
          ) : undefined
        }
      />
      <CardContent className="flex flex-1 flex-col gap-3">
        {q.isError ? (
          <ErrorState title="Spending could not be loaded" onRetry={() => q.refetch()} />
        ) : q.isLoading ? (
          <div role="status" aria-busy="true" className="flex flex-col gap-4 pt-1">
            <span className="sr-only">Loading…</span>
            {[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-9 w-full" />)}
          </div>
        ) : s.rows.length === 0 ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-1 py-6 text-center">
            <p className="text-[14px] font-semibold">Nothing spent in {name} yet</p>
            {previous && <p className="type-meta text-muted-foreground">{monthLong(previous.month)} came to {amount(s.previousTotal)}.</p>}
          </div>
        ) : (
          <>
            <ul className="-mx-2 flex flex-col" aria-label={`Spending by category in ${name}, with ${previous ? monthLong(previous.month) : "last month"} for comparison`}>
              {s.rows.map((r) => {
                const tone = toneVar(r.tone ?? -1);
                const label = `${r.name}: ${amount(r.total)}${previous ? `, ${monthLong(previous.month)} ${amount(r.previous)}` : ""}${r.folded ? `, ${r.folded} smaller categories` : ""}`;
                return (
                  <li key={r.key} className="row-in">
                    <Link
                      href={categoryHref(r.categoryId) ?? spendingHref(current!.month, r)}
                      aria-label={`${label}. ${r.key === "other" ? "Open Statistics" : r.categoryId ? "Open the category" : "Show these transactions"}`}
                      className="press group/row grid grid-cols-[minmax(0,1fr)_auto_16px] items-center gap-x-3 gap-y-1.5 rounded-lg px-2 py-2 outline-none hover:bg-muted/70 focus-visible:bg-muted/70 focus-visible:outline-2 focus-visible:outline-solid focus-visible:-outline-offset-2 focus-visible:outline-ring md:grid-cols-[minmax(0,150px)_minmax(0,1fr)_auto_16px]"
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="tone-dot" data-tone={toneSlot(r.tone ?? -1)} aria-hidden="true" />
                        <span className="truncate text-[14px] font-[560]">{r.name}{r.folded ? <span className="font-normal text-muted-foreground"> ({r.folded})</span> : null}</span>
                      </span>
                      <span className="col-span-3 row-start-2 flex flex-col gap-[3px] md:col-span-1 md:col-start-2 md:row-start-1" aria-hidden="true">
                        <span className="h-2 rounded-full" style={{ background: `color-mix(in srgb, ${tone} 14%, var(--muted))` }}>
                          <span className="block h-full min-w-1 rounded-full" style={{ width: `${(r.total / scale) * 100}%`, background: tone }} />
                        </span>
                        {previous && (
                          <span className="h-[3px] rounded-full">
                            <span className="block h-full rounded-full bg-[var(--chart-muted)] opacity-70" style={{ width: `${(r.previous / scale) * 100}%` }} />
                          </span>
                        )}
                      </span>
                      <span className="flex flex-col items-end leading-tight md:col-start-3">
                        <span className="text-[14px] font-[640] tabular-nums">{amount(r.total)}</span>
                        {previous && <span className="type-caption tabular-nums text-muted-foreground">{prevShort} {amount(r.previous)}</span>}
                      </span>
                      <ChevronRight className="size-4 text-muted-foreground opacity-60 transition-opacity group-hover/row:opacity-100 md:col-start-4" aria-hidden="true" />
                    </Link>
                  </li>
                );
              })}
            </ul>
            <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 type-caption text-muted-foreground">
              <span className="flex items-center gap-1.5"><span className="h-2 w-3.5 rounded-full bg-foreground/70" aria-hidden="true" />{name}{current?.running ? " so far" : ""}</span>
              {previous && <span className="flex items-center gap-1.5"><span className="h-[3px] w-3.5 rounded-full bg-[var(--chart-muted)]" aria-hidden="true" />{monthLong(previous.month)}, whole month</span>}
              <span className="ml-auto">Without transfers, card bills and trips</span>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}
