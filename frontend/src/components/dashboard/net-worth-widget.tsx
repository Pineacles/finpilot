"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import { Wallet } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading, ToneDot } from "@/components/fp/card-heading";
import { ChangePill } from "@/components/fp/change-pill";
import { trendStroke } from "@/components/fp/chart-utils";
import { ChartSkeleton } from "@/components/fp/lazy-chart";
import { NET_WORTH_CHART_CLASS } from "./net-worth-chart-class";
import { rangeTrend } from "@/lib/portfolio";
import { ErrorState } from "@/components/fp/states";
import { Refreshing } from "@/components/fp/refreshing";
import { Money } from "@/components/fp/money";
import { balanceDomain, monthChange, monthTicks, NET_WORTH_DAYS, splitShares, type NetWorthRange } from "@/lib/dashboard";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { accountTone, toneVar, type ToneSlot } from "@/lib/tone";
import { amount, pct, zurichDay } from "@/lib/format";
import { useOverviewQuery } from "@/hooks/queries";
import { useNetWorthQuery } from "@/hooks/use-screen-data";

// The chart library loads right after first paint, in its own chunk; the skeleton holds its space.
const NetWorthChart = dynamic(() => import("./net-worth-chart"), {
  ssr: false,
  loading: () => <ChartSkeleton chartClassName={NET_WORTH_CHART_CLASS} />,
});

const PARTS: { key: "bank" | "depot" | "held" | "card"; label: string; tone: ToneSlot }[] = [
  { key: "bank", label: "Bank", tone: accountTone("bank") },
  { key: "depot", label: "Depot", tone: accountTone("depot") },
  { key: "held", label: "Pension (paid in)", tone: accountTone("savings") },
  { key: "card", label: "Card owed", tone: accountTone("credit_card") },
];

/** The loud figure of the screen: net worth, this month's change, a 6-month line and the split bar. */
export function NetWorthWidget() {
  const overview = useOverviewQuery();
  const [range, setRange] = useState<NetWorthRange>("6M");
  const series = useNetWorthQuery(NET_WORTH_DAYS[range]);
  // The month change always reads the daily 6-month series, so a downsampled "all" cannot skew it.
  const recent = useNetWorthQuery(NET_WORTH_DAYS["6M"]);
  const points = series.data?.points;
  const today = zurichDay(new Date());

  const view = useMemo(() => {
    if (!points?.length) return null;
    const rows = points.map((p) => ({ date: p.date, value: p.net_worth }));
    const end = points[points.length - 1];
    return { rows, ticks: monthTicks(rows.map((r) => r.date), 6), end, domain: balanceDomain(rows.map((r) => r.value)) };
  }, [points]);

  const netWorth = overview.data?.net_worth;
  const change = useMemo(
    () => (recent.data?.points && netWorth !== undefined ? monthChange(recent.data.points.map((p) => ({ date: p.date, net_worth: p.net_worth })), netWorth, today) : null),
    [recent.data, netWorth, today],
  );
  const stroke = trendStroke(rangeTrend(view?.rows.map((r) => r.value) ?? []));

  const shares = view
    ? splitShares([
        { key: "bank", value: view.end.bank + view.end.cash },
        { key: "depot", value: view.end.portfolio },
        { key: "held", value: view.end.held ?? 0 },
        { key: "card", value: view.end.card },
      ])
    : [];
  const values: Record<string, number> = view ? { bank: view.end.bank + view.end.cash, depot: view.end.portfolio, held: view.end.held ?? 0, card: view.end.card } : {};

  return (
    <Card className="h-full">
      <CardHeading
        icon={Wallet}
        kind="worth"
        title="Net worth"
        action={<Link href={`/stats?period=${range === "1M" || range === "3M" ? "3" : range === "6M" ? "6" : "12"}#net-worth`} className="type-meta inline-flex min-h-11 items-center font-semibold text-primary underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring md:min-h-0">Details</Link>}
      />
      <CardContent className="grid grid-cols-1 gap-5 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] md:gap-6">
        <div className="flex min-w-0 flex-col gap-3">
          {overview.isError ? (
            <ErrorState title="Net worth could not be loaded" onRetry={() => overview.refetch()} />
          ) : overview.data ? (
            <>
              <Money value={overview.data.net_worth} size="hero" />
              <div className="flex flex-wrap items-center gap-2">
                {change && <ChangePill amount={change.change} suffix={change.fraction !== null ? `(${pct(change.fraction)}) this month` : "this month"} />}
              </div>
            </>
          ) : (
            <div role="status" aria-busy="true">
              <span className="sr-only">Loading…</span>
              <Skeleton className="h-[54px] w-64 max-w-full" />
              <Skeleton className="mt-3 h-6 w-40" />
            </div>
          )}

          {shares.length > 0 && (
            <div className="mt-auto flex flex-col gap-2.5 pt-2">
              <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={`Split: ${PARTS.filter((p) => values[p.key]).map((p) => `${p.label} ${amount(values[p.key])}`).join(", ")}`}>
                {shares.map((s) => (
                  <span key={s.key} style={{ flexGrow: s.fraction, background: toneVar(PARTS.find((p) => p.key === s.key)!.tone) }} />
                ))}
              </div>
              <ul className="flex flex-col gap-1">
                {PARTS.filter((p) => values[p.key]).map((p) => (
                  <li key={p.key} className="flex items-center gap-2 type-meta">
                    <ToneDot tone={p.tone} />
                    <span className="text-muted-foreground">{p.label}</span>
                    <span className="font-semibold tabular-nums text-foreground">{amount(values[p.key])}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="flex min-w-0 flex-col gap-2">
          <SegmentedControl<NetWorthRange> aria-label="Chart range" size="sm" className="self-end" value={range} onValueChange={setRange} options={(Object.keys(NET_WORTH_DAYS) as NetWorthRange[]).map((r) => ({ value: r, label: r === "all" ? "All" : r }))} />
          {series.isError ? (
            <ErrorState title="The history could not be loaded" message="The figure on the left is up to date." onRetry={() => series.refetch()} />
          ) : view ? (
            <Refreshing active={series.isPlaceholderData}><NetWorthChart rows={view.rows} ticks={view.ticks} domain={view.domain} stroke={stroke} resolution={series.data?.resolution} endValue={view.end.net_worth} /></Refreshing>
          ) : (
            <ChartSkeleton chartClassName={NET_WORTH_CHART_CLASS} />
          )}
        </div>
      </CardContent>
    </Card>
  );
}
