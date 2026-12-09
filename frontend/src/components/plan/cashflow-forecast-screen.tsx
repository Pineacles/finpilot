"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { AlertTriangle, CalendarClock, Info, LineChart } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { CardHeading } from "@/components/fp/card-heading";
import { trendStroke } from "@/components/fp/chart-utils";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ChartSkeleton } from "@/components/fp/lazy-chart";
import { Money } from "@/components/fp/money";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { CASHFLOW_CHART_CLASS } from "./cashflow-chart-class";
import { useCashflowForecast } from "@/hooks/use-cashflow-forecast";
import {
  HORIZONS, balanceAt, chartRows, evenTicks, eventsWithin, kindWord, lowestWithin,
  type ForecastSeries, type Horizon,
} from "@/lib/cashflow-forecast";
import { amount, dayMonth, fullDate, signed } from "@/lib/format";
import { rangeTrend } from "@/lib/portfolio";

const CashflowChart = dynamic(() => import("./cashflow-chart"), {
  ssr: false,
  loading: () => <ChartSkeleton chartClassName={CASHFLOW_CHART_CLASS} />,
});

/** Cash flow: where the bank accounts are heading in 30, 60 and 90 days, and what that rests on. */
export function CashflowForecastScreen() {
  const query = useCashflowForecast();
  const [horizon, setHorizon] = useState<Horizon>(60);
  const [pick, setPick] = useState<string>("total");
  const data = query.data;

  const selected: (ForecastSeries & { name: string; currency: string }) | null = useMemo(() => {
    if (!data) return null;
    if (pick !== "total") {
      const a = data.accounts.find((x) => x.id === pick);
      if (a) return a;
    }
    if (data.total) return { ...data.total, name: "All accounts", currency: data.currency };
    const first = data.accounts[0];
    return first ?? null;
  }, [data, pick]);

  const rows = useMemo(() => (data && selected ? chartRows(data.dates, selected.series, horizon) : []), [data, selected, horizon]);
  const events = useMemo(() => (data ? eventsWithin(data.events, data.as_of, horizon) : []), [data, horizon]);
  const wholeTotal = !!data?.total && (pick === "total" || !data.accounts.some((a) => a.id === pick));
  const shown = useMemo(() => (wholeTotal ? events : events.filter((e) => e.account_id === (data?.accounts.some((a) => a.id === pick) ? pick : data?.accounts[0]?.id))), [events, wholeTotal, data, pick]);

  if (query.isError && !data) return <ErrorState title="The projection could not be loaded" onRetry={() => query.refetch()} />;
  if (!data) {
    return (
      <LoadingBlock>
        <div className="flex flex-col gap-4"><div className="h-72 rounded-xl border border-border" /><SkeletonRows count={4} /></div>
      </LoadingBlock>
    );
  }
  if (!selected) {
    return (
      <EmptyState
        icon={LineChart}
        title="No bank account to project"
        description="Import a statement for a bank account and the projection appears here."
        action={<Button nativeButton={false} render={<Link href="/import" />}>Import a statement</Button>}
      />
    );
  }

  const options = [
    ...(data.total && data.accounts.length > 1 ? [{ value: "total", label: "All" }] : []),
    ...data.accounts.map((a) => ({ value: a.id, label: a.name })),
  ];
  const value = options.some((o) => o.value === pick) ? pick : options[0].value;
  const low = lowestWithin(data.dates, selected.series, horizon);
  const end = rows[rows.length - 1];
  const stroke = trendStroke(rangeTrend(rows.map((r) => r.balance)));
  const goesNegative = low !== null && low.balance < 0;

  return (
    <Refreshing active={query.isFetching && !query.isLoading}>
      <div className="stagger flex flex-col gap-4">
        <Card>
          <CardHeading
            icon={LineChart}
            kind="bank"
            title="Projected balance"
            description={`From today, ${fullDate(data.as_of)}. A projection from your recurring items and budgets, not a promise.`}
            action={<SegmentedControl<`${Horizon}`> aria-label="Days ahead" size="sm" value={`${horizon}`} onValueChange={(v) => setHorizon(Number(v) as Horizon)} options={HORIZONS.map((h) => ({ value: `${h}` as `${Horizon}`, label: `${h} days` }))} />}
          />
          <CardContent className="flex flex-col gap-4">
            {options.length > 1 && (
              <div className="-mx-1 overflow-x-auto px-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
                <SegmentedControl aria-label="Account" value={value} onValueChange={setPick} options={options} className="w-max [&>*]:whitespace-nowrap" />
              </div>
            )}
            <div className="grid grid-cols-3 gap-3">
              {HORIZONS.map((h) => {
                const b = balanceAt(selected, h);
                return (
                  <div key={h} className="flex min-w-0 flex-col gap-1 rounded-lg border border-border bg-card p-3" data-active={h === horizon ? "" : undefined}>
                    <span className="type-meta text-muted-foreground">In {h} days</span>
                    {b === null ? <span className="type-meta">-</span> : <Money value={b} size="sm" currency={false} tone={b < 0 ? "loss" : "foreground"} />}
                    {b !== null && <span className={`type-caption font-semibold tabular-nums ${b - selected.start < 0 ? "text-loss" : "text-gain"}`}>{signed(b - selected.start)}</span>}
                  </div>
                );
              })}
            </div>
            {rows.length > 1 && (
              <CashflowChart rows={rows} ticks={evenTicks(rows, 4)} stroke={stroke} name={selected.name} />
            )}
            <p className="type-meta text-muted-foreground">
              {`Today ${selected.currency} ${amount(selected.start)}`}
              {end ? `, on ${dayMonth(end.date)} ${amount(end.balance)}` : ""}
              {low ? `, lowest ${amount(low.balance)} on ${dayMonth(low.date)}` : ""}
            </p>
            {goesNegative && (
              <Badge variant="bad" className="h-auto self-start whitespace-normal py-1">
                <AlertTriangle aria-hidden="true" />
                This account would go below zero on {dayMonth(low.date)} unless something changes.
              </Badge>
            )}
          </CardContent>
        </Card>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 lg:items-start">
          <Card>
            <CardHeading icon={CalendarClock} kind="bills" title="Expected in the next days" description={`Income, subscriptions and recurring bills inside ${horizon} days.`} />
            <CardContent>
              {shown.length === 0 ? (
                <p className="type-meta text-muted-foreground">Nothing recurring is expected.</p>
              ) : (
                <ul className="flex max-h-[420px] flex-col overflow-y-auto [&>li+li]:border-t [&>li+li]:border-border" aria-label="Expected payments">
                  {shown.slice(0, 40).map((e, i) => (
                    <li key={`${e.date}-${e.label}-${i}`} className="flex min-h-[48px] items-center gap-3 py-2">
                      <span className="type-meta w-14 shrink-0 text-muted-foreground">{dayMonth(e.date)}</span>
                      <span className="flex min-w-0 flex-1 flex-col">
                        <span className="truncate text-[14px] font-medium" translate="no">{e.label}</span>
                        <span className="type-caption text-muted-foreground">{kindWord(e.kind)}</span>
                      </span>
                      <Money value={e.amount} size="row" state={e.amount > 0 ? "income" : "booked"} />
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeading icon={Info} title="What this assumes" description="Change these by adjusting budgets, subscriptions or tracked bills." />
            <CardContent>
              <ul className="flex flex-col gap-3" aria-label="Assumptions">
                {data.assumptions.map((a) => (
                  <li key={a.kind} className="text-[13.5px] leading-snug">{a.text}</li>
                ))}
              </ul>
              <div className="mt-4 flex flex-wrap gap-2">
                <Button size="sm" variant="outline" nativeButton={false} render={<Link href="/subscriptions" />}>Subscriptions</Button>
                <Button size="sm" variant="outline" nativeButton={false} render={<Link href="/budgets" />}>Budgets</Button>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>
    </Refreshing>
  );
}
