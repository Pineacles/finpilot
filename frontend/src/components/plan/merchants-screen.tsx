"use client";

import { useState } from "react";
import Link from "next/link";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Store } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Strip } from "@/components/plan/averages-screen";
import { PageActions } from "@/components/shell/page-actions";
import { screensApi } from "@/lib/api";
import type { MerchantSpending, MerchantSpendingResponse } from "@/lib/finance-types";
import { amount } from "@/lib/format";
import { merchantHref } from "@/lib/category-averages";
import { monthLong } from "@/lib/plan";
import { cn } from "@/lib/utils";

type Months = "3" | "6" | "12";
const PAGE = 50;
const MAX = 200;

// One explicit grid for the header and every row (md and up): merchant, month strip, payments and
// average, total, share. On the phone a row is three lines.
const COLS = "md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_130px_100px_120px]";

function Row({ m, labels, months }: { m: MerchantSpending; labels: string[]; months: number }) {
  const from = labels[0];
  const to = labels[labels.length - 1];
  return (
    <li className="row-in">
      <div className={cn("grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 px-1 py-2.5 md:px-2", COLS)}>
        <Link
          href={merchantHref(m.merchant, from, to)}
          title={`Open the payments to ${m.merchant}`}
          className="col-start-1 row-start-1 min-w-0 truncate rounded-sm text-[14.5px] font-[620] outline-none hover:underline focus-visible:underline focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring"
          translate="no"
        >
          {m.merchant}
        </Link>
        <span className="col-start-2 row-start-1 text-right text-[15px] font-[680] tabular-nums md:col-start-4">{amount(m.total)}</span>
        <span className="col-span-2 col-start-1 row-start-2 md:col-span-1 md:col-start-2 md:row-start-1">
          <Strip series={m.series} labels={labels} color="var(--primary)" />
        </span>
        <span className="type-caption col-span-2 col-start-1 row-start-3 flex items-center justify-between gap-3 tabular-nums text-muted-foreground md:col-span-1 md:col-start-3 md:row-start-1 md:flex-col md:items-end md:gap-0">
          <span>{m.payments} {m.payments === 1 ? "payment" : "payments"}</span>
          <span>{amount(m.average)} each</span>
        </span>
        <span className="col-span-2 col-start-1 row-start-4 flex items-center gap-2 md:col-span-1 md:col-start-5 md:row-start-1" aria-label={`${m.share.toFixed(1)} percent of spending over ${months} months`}>
          <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted" aria-hidden="true"><span className="block h-full rounded-full bg-primary" style={{ width: `${Math.min(100, Math.max(m.share, m.share > 0 ? 2 : 0))}%` }} /></span>
          <span className="type-caption w-11 text-right tabular-nums text-muted-foreground">{m.share.toFixed(1)} %</span>
        </span>
      </div>
    </li>
  );
}

function List({ data, limit, onMore }: { data: MerchantSpendingResponse; limit: number; onMore: () => void }) {
  const first = data.month_labels[0];
  const last = data.month_labels[data.month_labels.length - 1];
  return (
    <>
      <p className="type-meta mb-3 text-muted-foreground">
        {amount(data.total)} {data.currency} at {data.merchant_count} {data.merchant_count === 1 ? "merchant" : "merchants"}, {monthLong(first)} to {monthLong(last)} (the running month included).
      </p>
      <div className={cn("hidden items-center gap-x-3 px-2 pb-1 type-caption text-muted-foreground md:grid", COLS)} aria-hidden="true">
        <span className="col-start-1">Merchant</span>
        <span className="col-start-2">Month by month</span>
        <span className="col-start-3 text-right">Payments</span>
        <span className="col-start-4 text-right">Total</span>
        <span className="col-start-5">Share</span>
      </div>
      <ul className="flex flex-col divide-y divide-border/60" aria-label="Spending per merchant">
        {data.merchants.map((m) => <Row key={m.merchant} m={m} labels={data.month_labels} months={data.months} />)}
      </ul>
      {data.merchant_count > data.merchants.length && (
        <div className="flex flex-col items-center gap-2 pt-1">
          <p className="type-caption text-muted-foreground">Showing the top {data.merchants.length} of {data.merchant_count}.</p>
          {limit < MAX && <Button variant="outline" onClick={onMore}>Show more</Button>}
        </div>
      )}
    </>
  );
}

/** Where the money went, merchant by merchant, for the period picked: total, payments, average,
 *  share and a bar per month; each name opens the payments filtered to that merchant. */
export function MerchantsScreen() {
  const [months, setMonths] = useState<Months>("6");
  const [limit, setLimit] = useState(PAGE);
  const q = useQuery({
    queryKey: ["merchant-spending", Number(months), limit],
    queryFn: () => screensApi.merchantSpending(Number(months), limit),
    placeholderData: keepPreviousData,
  });
  const data = q.data;
  return (
    <div className="flex max-w-[980px] flex-col gap-4">
      <PageActions>
        <SegmentedControl<Months> aria-label="Period" value={months} onValueChange={(v) => { setMonths(v); setLimit(PAGE); }} options={[{ value: "3", label: "3M" }, { value: "6", label: "6M" }, { value: "12", label: "12M" }]} />
      </PageActions>
      <Card>
        <CardHeading icon={Store} kind="bills" title="Where the money went" description="Spending per merchant, largest first. Transfers and card bills are left out." />
        <CardContent className="flex flex-col gap-3">
          <Refreshing active={q.isPlaceholderData} className="flex flex-col gap-3 pt-2">
            {q.isError && !data ? (
              <ErrorState title="Merchants could not be loaded" message="Check your connection and try again." onRetry={() => void q.refetch()} />
            ) : !data ? (
              <LoadingBlock><Skeleton className="h-64" /></LoadingBlock>
            ) : data.merchants.length === 0 ? (
              <EmptyState icon={Store} title="No spending in this period" description="Merchants appear as payments come in." />
            ) : (
              <List data={data} limit={limit} onMore={() => setLimit((l) => Math.min(MAX, l + PAGE))} />
            )}
          </Refreshing>
        </CardContent>
      </Card>
    </div>
  );
}
