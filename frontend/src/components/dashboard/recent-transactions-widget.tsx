"use client";

import { useMemo } from "react";
import Link from "next/link";
import { ArrowLeftRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { CardHeading, ToneDot } from "@/components/fp/card-heading";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { StatusBadge } from "@/components/fp/status-badge";
import { initial, rowState } from "@/lib/activity";
import { listDate } from "@/lib/format";
import { toneSlot } from "@/lib/tone";
import { useOverviewQuery } from "@/hooks/queries";
import { useReviewCount } from "@/hooks/use-review-count";
import { useActivityQuery, useToneCategoriesQuery } from "@/hooks/use-screen-data";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

/** The five newest transactions, neutral initials with a category dot. */
export function RecentTransactionsWidget() {
  // As many rows as the layout has room for: a tall desktop card shows 8, anything compact 5.
  const tall = useMediaQuery("(min-width: 1024px) and (min-height: 900px)");
  const count = tall ? 8 : 5;
  const activity = useActivityQuery(count);
  const categories = useToneCategoriesQuery();
  const accounts = useOverviewQuery();
  const review = useReviewCount();
  const tone = useMemo(() => new Map((categories.data ?? []).map((c) => [c.id, c.color_index])), [categories.data]);
  const names = useMemo(() => new Map((accounts.data?.accounts ?? []).map((a) => [a.id, a.name])), [accounts.data]);
  const rows = useMemo(() => (activity.data ?? []).filter((t) => t.status !== "void").slice(0, count), [activity.data, count]);

  return (
    <Card className="h-full">
      <CardHeading
        icon={ArrowLeftRight}
        title="Recent"
        action={
          review > 0 ? (
            <Badge variant="transfer" render={<Link href="/review" />}>{review} to review</Badge>
          ) : (
            <Link href="/transactions" className="type-meta font-semibold text-primary underline-offset-2 hover:underline">All activity</Link>
          )
        }
      />
      <CardContent>
        {activity.isError ? (
          <ErrorState title="Recent activity could not be loaded" onRetry={() => activity.refetch()} />
        ) : activity.isLoading ? (
          <LoadingBlock><SkeletonRows count={5} /></LoadingBlock>
        ) : rows.length === 0 ? (
          <EmptyState icon={ArrowLeftRight} title="No activity yet. Import a statement to get started." action={<Button variant="outline" nativeButton={false} render={<Link href="/import" />}>Import a statement</Button>} className="border-0 p-2" />
        ) : (
          <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
            {rows.map((t) => {
              const state = rowState(t);
              const idx = t.category_id ? tone.get(t.category_id) : null;
              return (
                <li key={t.id}>
                  <Link href={`/transactions?tx=${encodeURIComponent(t.id)}`} className="press -mx-2 flex min-h-[52px] items-center gap-3 rounded-lg px-2 py-2 outline-none hover:bg-muted/60 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring">
                    <span className={cn("tone-chip size-9 shrink-0 text-[13px] font-semibold text-foreground", state === "pending" && "border-[1.5px] border-dashed border-pending/60 bg-transparent shadow-none")} aria-hidden="true">
                      {initial(t.merchant)}
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-[14px] font-semibold leading-tight" translate="no">{t.merchant}</span>
                      <span className="flex min-w-0 items-center gap-1.5 type-meta text-muted-foreground">
                        {t.category_id && <ToneDot tone={toneSlot(idx ?? -1)} />}
                        <span className="truncate">{[t.category_name, names.get(t.account_id), listDate(t.date)].filter(Boolean).join(", ")}</span>
                      </span>
                    </span>
                    <span className="flex flex-col items-end gap-1">
                      <Money value={t.amount} size="row" state={state} />
                      {state === "pending" && <StatusBadge status="pending" className="h-5" />}
                    </span>
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
