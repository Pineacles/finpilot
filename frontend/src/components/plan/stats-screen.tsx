"use client";

import { useMemo, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Bar, BarChart, Cell, AreaChart, Area } from "recharts";
import { BarChart3, PieChart, Table2, TrendingUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { StatsSkeleton } from "@/components/fp/page-skeletons";
import { PageActions } from "@/components/shell/page-actions";
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, StackTooltipContent, Tooltip, XAxis, YAxis, chartTheme, steadyTooltip, trendStroke, chartMotion } from "@/components/fp/chart";
import { screensApi } from "@/lib/api";
import { amount, amountInt, fullDate, signed } from "@/lib/format";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { categoryBars, monthLong, monthShort, stackMonths } from "@/lib/plan";
import { niceScale, rangeTrend } from "@/lib/portfolio";
import { balanceDomain, balanceLineType, monthTicks } from "@/lib/dashboard";
import { toneVar } from "@/lib/tone";
import { cn } from "@/lib/utils";

type Months = "3" | "6" | "12";
const DAYS: Record<Months, number> = { "3": 92, "6": 183, "12": 365 };

function CategoryBars({ months }: { months: NonNullable<ReturnType<typeof useSpending>["data"]>["months"] }) {
  const [asTable, setAsTable] = useState(false);
  const cur = months[months.length - 1];
  const prev = months[months.length - 2];
  const bars = categoryBars(cur, prev);
  const max = Math.max(1, ...bars.map((b) => Math.max(b.total, b.previous)));
  const total = bars.reduce((s, b) => s + b.total, 0);
  return (
    <Card>
      <CardHeading icon={PieChart} kind="bank" title="Spending by category" description={`${monthLong(cur.month)}${cur.running ? " so far" : ""}`} />
      <CardContent className="flex flex-col gap-3">
        <CardGapNote month={cur.month} />
        {bars.length === 0 ? (
          <EmptyState icon={PieChart} title="Nothing spent yet this month" description="Bars appear as purchases come in." />
        ) : asTable ? (
          <div className="max-h-[320px] overflow-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>Category</TableHead><TableHead className="text-right">{monthShort(cur.month)}</TableHead><TableHead className="text-right">{prev ? monthShort(prev.month) : "Before"}</TableHead><TableHead className="text-right">Change</TableHead></TableRow></TableHeader>
              <TableBody>{bars.map((b) => <TableRow key={b.key}><TableCell>{b.name}</TableCell><TableCell className="text-right tabular-nums">{amount(b.total)}</TableCell><TableCell className="text-right tabular-nums">{amount(b.previous)}</TableCell><TableCell className="text-right tabular-nums">{signed(b.change)}</TableCell></TableRow>)}</TableBody>
            </Table>
          </div>
        ) : (
          <ul className="flex flex-col gap-3" aria-label={`Spending by category, ${monthLong(cur.month)}`}>
            {bars.map((b) => (
              <li key={b.key} className="grid grid-cols-[minmax(0,92px)_1fr_auto] items-center gap-3 md:grid-cols-[minmax(0,110px)_1fr_auto]">
                <span className="flex min-w-0 items-center gap-2 text-[13.5px]"><span className="tone-dot" data-tone={b.tone == null ? "cm" : `c${b.tone + 1}`} aria-hidden="true" /><span className="truncate">{b.name}</span></span>
                <span className="relative h-[22px] rounded-[7px] bg-muted">
                  <span className="absolute inset-y-0 left-0 rounded-[7px]" style={{ width: `${(b.total / max) * 100}%`, background: toneVar(b.tone ?? -1) }} />
                  {b.previous > 0 && <span className="absolute -inset-y-0.5 w-0.5 bg-foreground/70" style={{ left: `${(b.previous / max) * 100}%` }} aria-hidden="true" />}
                </span>
                <span className="flex min-w-[84px] flex-col items-end">
                  <span className="text-[14px] font-[640] tabular-nums">{amount(b.total)}</span>
                  {prev && <span className={cn("type-caption tabular-nums font-semibold", b.change > 0 ? "text-loss" : b.change < 0 ? "text-gain" : "text-muted-foreground")}>{signed(b.change)} vs {monthShort(prev.month)}.</span>}
                </span>
              </li>
            ))}
          </ul>
        )}
        {bars.length > 0 && !asTable && (
          <>
            <div className="flex justify-between border-t border-border/60 pt-3 text-[13.5px]"><span className="text-muted-foreground">Total{cur.running ? " so far" : ""}</span><span className="font-[640] tabular-nums">{amount(total)}</span></div>
            {prev && <p className="type-caption flex flex-wrap gap-x-4 text-muted-foreground"><span>{monthLong(cur.month)}{cur.running ? " so far" : ""}, coloured by category</span><span className="flex items-center gap-1.5"><span className="h-3 w-0.5 bg-foreground/70" aria-hidden="true" />{monthLong(prev.month)} total ({amount(prev.total)})</span></p>}
          </>
        )}
        <div className="flex justify-end"><Button variant="ghost" size="sm" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}><Table2 data-icon="inline-start" aria-hidden="true" />{asTable ? "Show as chart" : "Show as table"}</Button></div>
      </CardContent>
    </Card>
  );
}

function useSpending(n: number) {
  return useQuery({ queryKey: ["spending-by-month", n], queryFn: () => screensApi.spendingByMonth(n, "category"), placeholderData: keepPreviousData });
}

function PerMonth({ data }: { data: NonNullable<ReturnType<typeof useSpending>["data"]> }) {
  const { series, rows } = useMemo(() => stackMonths(data.months, 5), [data]);
  const config = Object.fromEntries(series.map((s) => [s.key, { label: s.label, color: toneVar(s.tone ?? -1) }]));
  const chartRows: Record<string, string | number | boolean>[] = rows.map((r) => ({ ...r, label: monthShort(r.month), longLabel: `${monthLong(r.month)} ${r.month.slice(0, 4)}` }));
  const running = data.months.find((m) => m.running);
  const hasData = data.months.some((m) => m.total > 0);
  return (
    <Card>
      <CardHeading icon={BarChart3} kind="bank" title="Spending per month" />
      <CardContent className="flex flex-col gap-3">
        {!hasData ? <EmptyState icon={BarChart3} title="No spending in this period" /> : (
          <ChartFrame
            config={config}
            label={`Spending per month for the last ${data.months.length} months, stacked by category.`}
            rows={chartRows}
            columns={[{ key: "label", label: "Month" }, ...series.map((s) => ({ key: s.key, label: s.label, numeric: true, format: (v: unknown) => amount(Number(v)) })), { key: "total", label: "Total", numeric: true, format: (v: unknown) => amount(Number(v)) }]}
            chartClassName="h-[240px] aspect-auto"
          >
            <BarChart data={chartRows} margin={chartTheme.margin}>
              <CartesianGrid {...chartTheme.grid} />
              <XAxis dataKey="label" {...chartTheme.xAxis} />
              <YAxis {...chartTheme.yAxis} />
              <Tooltip
                cursor={chartTheme.barCursor}
                {...steadyTooltip}
                content={<StackTooltipContent series={series.map((s) => ({ key: s.key, label: s.label, color: toneVar(s.tone ?? -1) }))} labelKey="longLabel" note={(r) => (r.running ? "so far" : undefined)} />}
              />
              {series.map((s, i) => (
                <Bar key={s.key} dataKey={s.key} stackId="m" fill={toneVar(s.tone ?? -1)} stroke="var(--card)" strokeWidth={1} radius={i === series.length - 1 ? chartTheme.bar.radius : 0} {...chartMotion()}>
                  {chartRows.map((r) => <Cell key={String(r.month)} fillOpacity={r.running ? 0.55 : 1} />)}
                </Bar>
              ))}
            </BarChart>
          </ChartFrame>
        )}
        <ul className="type-caption flex flex-wrap gap-x-4 gap-y-1 text-muted-foreground" aria-label="Legend">
          {series.map((s) => <li key={s.key} className="flex items-center gap-1.5"><span className="size-2.5 rounded-sm" style={{ background: toneVar(s.tone ?? -1) }} aria-hidden="true" />{s.label}</li>)}
        </ul>
        {running && <p className="type-caption text-muted-foreground">{monthLong(running.month)} is still running, shown lighter.</p>}
      </CardContent>
    </Card>
  );
}

function NetWorth({ months }: { months: Months }) {
  const q = useQuery({ queryKey: ["net-worth", months], queryFn: () => screensApi.netWorth(DAYS[months]), placeholderData: keepPreviousData });
  const rows = (q.data?.points ?? []).map((p) => ({ date: p.date, net_worth: p.net_worth }));
  const scale = useMemo(() => niceScale([0, ...rows.map((r) => r.net_worth)]), [rows]);
  const first = q.data?.first_snapshot;
  const long = months !== "3";
  const stroke = trendStroke(rangeTrend(rows.map((r) => r.net_worth)));
  return (
    <Card className="lg:col-span-2">
      <CardHeading icon={TrendingUp} kind="worth" title={`Net worth over ${months} months`} />
      <CardContent className="flex flex-col gap-3">
        {q.isLoading ? <LoadingBlock><Skeleton className="h-[260px]" /></LoadingBlock> : q.isError || rows.length < 2 ? (
          q.isError ? <ErrorState title="Net worth could not be loaded" onRetry={() => q.refetch()} /> : <EmptyState icon={TrendingUp} title="Net worth appears once there are two days of data" />
        ) : (
          <>
            <ChartFrame
              config={{ net_worth: { label: "Net worth", color: stroke } }}
              label={`Net worth from ${rows[0].date} to ${rows[rows.length - 1].date}, from ${amountInt(rows[0].net_worth)} to ${amountInt(rows[rows.length - 1].net_worth)} CHF.`}
              rows={rows}
              columns={[{ key: "date", label: "Date" }, { key: "net_worth", label: "Net worth (CHF)", numeric: true, format: (v) => amount(Number(v)) }]}
              chartClassName="h-[240px] aspect-auto md:h-[280px]"
            >
              <AreaChart data={rows} margin={chartTheme.margin}>
                <AreaGradient id="nw" color={stroke} />
                <CartesianGrid {...chartTheme.grid} />
                <XAxis dataKey="date" {...chartTheme.xAxis} minTickGap={40} ticks={long ? monthTicks(rows.map((r) => r.date)) : undefined} tickFormatter={(d: string) => long ? monthShort(d.slice(0, 7)) : `${d.slice(8, 10)}.${d.slice(5, 7)}.`} />
                <YAxis {...chartTheme.yAxis} domain={[balanceDomain(rows.map((r) => r.net_worth))[0], scale.domain[1]]} ticks={scale.ticks.filter((t) => t >= balanceDomain(rows.map((r) => r.net_worth))[0])} width={52} />
                <MoneyTooltip data={rows} dataKey="net_worth" xKey="date" formatLabel={(d) => fullDate(String(d))} />
                <Area dataKey="net_worth" type={balanceLineType(q.data?.resolution)} stroke={stroke} strokeWidth={2.25} fill="url(#nw)" dot={false} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
              </AreaChart>
            </ChartFrame>
            {first && rows[0].date < first && <p className="type-caption text-muted-foreground">The portfolio counts as 0 before {first}, the day of its first snapshot, so the line before that date shows bank and card only.</p>}
          </>
        )}
      </CardContent>
    </Card>
  );
}

export function StatsScreen() {
  const [months, setMonths] = useState<Months>("6");
  const spending = useSpending(Number(months));
  return (
    <div className="flex flex-col gap-4">
      <PageActions>
        <SegmentedControl<Months> aria-label="Period" value={months} onValueChange={setMonths} options={[{ value: "3", label: "3M" }, { value: "6", label: "6M" }, { value: "12", label: "12M" }]} />
      </PageActions>
      {spending.isLoading ? (
        <StatsSkeleton />
      ) : spending.isError || !spending.data ? (
        <ErrorState title="Spending could not be loaded" onRetry={() => spending.refetch()} />
      ) : (
        <Refreshing active={spending.isPlaceholderData}><div className="stagger grid gap-4 lg:grid-cols-2 lg:items-start">
          <CategoryBars months={spending.data.months} />
          <PerMonth data={spending.data} />
          <NetWorth months={months} />
        </div></Refreshing>
      )}
    </div>
  );
}
