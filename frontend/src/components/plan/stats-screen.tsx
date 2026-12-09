"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Bar, BarChart, Cell, AreaChart, Area } from "recharts";
import { BarChart3, ChevronDown, PieChart, Scale, Store, Table2, TrendingUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardHeading } from "@/components/fp/card-heading";
import { CategoryLink } from "@/components/fp/category-link";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { StatsSkeleton } from "@/components/fp/page-skeletons";
import { PageActions } from "@/components/shell/page-actions";
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, StackTooltipContent, Tooltip, XAxis, YAxis, chartTheme, steadyTooltip, trendStroke, chartMotion, useReducedMotion } from "@/components/fp/chart";
import { screensApi } from "@/lib/api";
import { amount, amountInt, fullDate } from "@/lib/format";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { monthLong, monthShort, stackMonths } from "@/lib/plan";
import { breakdown, resolveActive, type BreakdownRow } from "@/lib/category-averages";
import { useCountUpText } from "@/hooks/use-count-up";
import { niceScale, rangeTrend } from "@/lib/portfolio";
import { balanceDomain, balanceLineType, monthTicks } from "@/lib/dashboard";
import { toneVar } from "@/lib/tone";
import { cn } from "@/lib/utils";


/** Categories kept on their own in the breakdown and in the monthly chart: one list, so both fold the
 *  same ones into Other and the counts and colours agree. */
const TOP_ROWS = 6;
const SOFT = 0.38; // opacity of what is not highlighted
const FAST = 0.18; // seconds: bars and the Other list

/** An amount that tweens to its new value in 200 ms (instantly under reduced motion). */
function Tween({ value }: { value: number }) {
  const ref = useCountUpText(value, true, amount, 200);
  return <span ref={ref}>{amount(value)}</span>;
}

type Months = "3" | "6" | "12";
const DAYS: Record<Months, number> = { "3": 92, "6": 183, "12": 365 };
type SpendingData = NonNullable<ReturnType<typeof useSpending>["data"]>;
interface Highlight { active: string | null; setActive: (key: string | null) => void }

function BreakdownItem({ row, max, hl, child }: { row: BreakdownRow; max: number; hl: Highlight; child?: boolean }) {
  const reduced = useReducedMotion();
  const dim = hl.active != null && hl.active !== row.key;
  const on = hl.active === row.key;
  const color = toneVar(row.tone ?? -1);
  return (
    <li
      onPointerEnter={() => hl.setActive(row.key)}
      onPointerLeave={() => hl.setActive(null)}
      onFocus={() => hl.setActive(row.key)}
      onBlur={() => hl.setActive(null)}
      style={{ opacity: dim ? SOFT : 1 }}
      className={cn(
        "relative grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-lg px-2 py-1.5 transition-[opacity,background-color] duration-150 motion-reduce:transition-none md:grid-cols-[minmax(0,130px)_1fr_auto]",
        on && "bg-muted/80",
        "hover:bg-muted/60 focus-within:bg-muted/80",
        child && "ml-4",
      )}
    >
      <span className="col-start-1 row-start-1 flex min-w-0 items-center gap-2 text-[13.5px] md:col-auto md:row-auto">
        <span className="tone-dot" style={{ ["--tone" as string]: color }} aria-hidden="true" />
        {/* The link stretches over the whole row, so a tap anywhere opens the category. */}
        <CategoryLink categoryId={row.key === "uncategorized" ? "uncategorized" : row.categoryId} className="truncate after:absolute after:inset-0 after:content-['']" title={`${row.name}: open the category`}>{row.name}</CategoryLink>
      </span>
      <span className="relative col-span-2 row-start-2 h-[22px] rounded-[7px] bg-muted md:col-span-1 md:row-auto" aria-hidden="true">
        <motion.span
          className="absolute inset-y-0 left-0 rounded-[7px]"
          style={{ background: color }}
          initial={false}
          animate={{ width: `${max > 0 ? (row.total / max) * 100 : 0}%` }}
          transition={{ duration: reduced ? 0 : FAST, ease: "easeOut" }}
        />
      </span>
      <span className="col-start-2 row-start-1 flex min-w-[84px] flex-col items-end md:col-auto md:row-auto">
        <span className="text-[14px] font-[640] tabular-nums"><Tween value={row.total} /></span>
        <span className="type-caption tabular-nums text-muted-foreground">{row.share.toFixed(1)} %</span>
      </span>
    </li>
  );
}

function CategoryBars({ data, months, hl, otherOpen, setOtherOpen }: { data: SpendingData; months: Months; hl: Highlight; otherOpen: boolean; setOtherOpen: (v: boolean) => void }) {
  const [asTable, setAsTable] = useState(false);
  const reduced = useReducedMotion();
  const cur = data.months[data.months.length - 1];
  const first = data.months[0];
  const b = useMemo(() => breakdown(data.months, TOP_ROWS), [data]);
  const max = Math.max(1, ...[...b.head, ...(b.other ? [b.other] : [])].map((r) => r.total));
  const rowsAll = [...b.head, ...b.rest];
  const period = `${monthLong(first.month)} to ${monthLong(cur.month)}${cur.running ? " (running)" : ""}`;
  const shown = new Set([...b.head.map((r) => r.key), ...(b.other ? ["other"] : []), ...(otherOpen ? b.rest.map((r) => r.key) : [])]);
  const effective: Highlight = { active: resolveActive(hl.active, shown), setActive: hl.setActive };
  return (
    <Card>
      <CardHeading
        icon={PieChart}
        kind="bank"
        title="Spending by category"
        description={`Last ${months} months, ${period}`}
        action={
          <div className="flex items-center gap-1">
            <Button variant="ghost" size="sm" nativeButton={false} render={<Link href="/stats/merchants" />}><Store data-icon="inline-start" aria-hidden="true" /><span className="max-sm:sr-only">Merchants</span></Button>
            <Button variant="ghost" size="sm" nativeButton={false} render={<Link href="/averages" />}><Scale data-icon="inline-start" aria-hidden="true" /><span className="max-sm:sr-only">Averages</span></Button>
          </div>
        }
      />
      <CardContent className="flex flex-col gap-3">
        <CardGapNote month={cur.month} />
        {rowsAll.length === 0 ? (
          <EmptyState icon={PieChart} title="Nothing spent in this period" description="Bars appear as purchases come in." />
        ) : asTable ? (
          <div className="max-h-[360px] overflow-auto rounded-lg border">
            <Table>
              <TableHeader><TableRow><TableHead>Category</TableHead><TableHead className="text-right">Total</TableHead><TableHead className="text-right">Share</TableHead></TableRow></TableHeader>
              <TableBody>{rowsAll.map((r) => <TableRow key={r.key}><TableCell><CategoryLink categoryId={r.key === "uncategorized" ? "uncategorized" : r.categoryId}>{r.name}</CategoryLink></TableCell><TableCell className="text-right tabular-nums">{amount(r.total)}</TableCell><TableCell className="text-right tabular-nums">{r.share.toFixed(1)} %</TableCell></TableRow>)}</TableBody>
            </Table>
          </div>
        ) : (
          <ul className="-mx-2 flex flex-col" aria-label={`Spending by category, last ${months} months`}>
            {b.head.map((r) => <BreakdownItem key={r.key} row={r} max={max} hl={effective} />)}
            {b.other && (
              <>
                <li
                  onPointerEnter={() => hl.setActive("other")}
                  onPointerLeave={() => hl.setActive(null)}
                  style={{ opacity: effective.active != null && effective.active !== "other" ? SOFT : 1 }}
                  className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-lg px-2 py-1.5 transition-opacity duration-150 hover:bg-muted/60 motion-reduce:transition-none md:grid-cols-[minmax(0,130px)_1fr_auto]"
                >
                  {/* min-h-11 = a real 44px box; -my-2 pulls it back so the row stays 34px tall. */}
                  <button
                    type="button"
                    aria-expanded={otherOpen}
                    aria-controls="other-categories"
                    onClick={() => setOtherOpen(!otherOpen)}
                    onFocus={() => hl.setActive("other")}
                    onBlur={() => hl.setActive(null)}
                    className="col-start-1 row-start-1 -my-2 -ml-1 flex min-h-11 min-w-0 items-center gap-1.5 rounded-md px-1 text-left md:col-auto md:row-auto text-[13.5px] outline-none hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
                  >
                    <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform duration-150 motion-reduce:transition-none", !otherOpen && "-rotate-90")} aria-hidden="true" />
                    <span className="truncate">Other</span>
                    <span className="type-caption shrink-0 text-muted-foreground">({b.rest.length})</span>
                    <span className="sr-only">{otherOpen ? "Hide the smaller categories" : "Show the smaller categories"}</span>
                  </button>
                  <span className="relative col-span-2 row-start-2 h-[22px] rounded-[7px] bg-muted md:col-span-1 md:row-auto" aria-hidden="true">
                    <motion.span className="absolute inset-y-0 left-0 rounded-[7px]" style={{ background: toneVar(-1) }} initial={false} animate={{ width: `${(b.other.total / max) * 100}%` }} transition={{ duration: reduced ? 0 : FAST, ease: "easeOut" }} />
                  </span>
                  <span className="col-start-2 row-start-1 flex min-w-[84px] flex-col items-end md:col-auto md:row-auto">
                    <span className="text-[14px] font-[640] tabular-nums"><Tween value={b.other.total} /></span>
                    <span className="type-caption tabular-nums text-muted-foreground">{b.other.share.toFixed(1)} %</span>
                  </span>
                </li>
                <li id="other-categories" className="list-none">
                  <AnimatePresence initial={false}>
                    {otherOpen && (
                      <motion.ul
                        key="rest"
                        className="flex flex-col overflow-hidden"
                        initial={{ height: 0, opacity: 0 }}
                        animate={{ height: "auto", opacity: 1 }}
                        exit={{ height: 0, opacity: 0 }}
                        transition={{ duration: reduced ? 0 : FAST, ease: "easeOut" }}
                        aria-label="Smaller categories"
                      >
                        {b.rest.map((r) => <BreakdownItem key={r.key} row={r} max={max} hl={effective} child />)}
                      </motion.ul>
                    )}
                  </AnimatePresence>
                </li>
              </>
            )}
          </ul>
        )}
        {rowsAll.length > 0 && !asTable && (
          <div className="flex justify-between border-t border-border/60 pt-3 text-[13.5px]"><span className="text-muted-foreground">Total{cur.running ? " so far" : ""}</span><span className="font-[640] tabular-nums"><Tween value={b.total} /></span></div>
        )}
        <div className="flex items-center justify-between gap-3">
          <p className="type-caption text-muted-foreground">Each category opens its page.</p>
          <Button variant="ghost" size="sm" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}><Table2 data-icon="inline-start" aria-hidden="true" />{asTable ? "Show as chart" : "Show as table"}</Button>
        </div>
      </CardContent>
    </Card>
  );
}

function useSpending(n: number) {
  return useQuery({ queryKey: ["spending-by-month", n], queryFn: () => screensApi.spendingByMonth(n, "category"), placeholderData: keepPreviousData });
}

function PerMonth({ data, hl, otherOpen, setOtherOpen }: { data: SpendingData; hl: Highlight; otherOpen: boolean; setOtherOpen: (v: boolean) => void }) {
  const b = useMemo(() => breakdown(data.months, TOP_ROWS), [data]);
  const { series, rows } = useMemo(() => stackMonths(data.months, TOP_ROWS, b.head.map((r) => r.key)), [data, b]);
  const config = Object.fromEntries(series.map((s) => [s.key, { label: s.label, color: toneVar(s.tone ?? -1) }]));
  const chartRows: Record<string, string | number | boolean>[] = rows.map((r) => ({ ...r, label: monthShort(r.month), longLabel: `${monthLong(r.month)} ${r.month.slice(0, 4)}` }));
  const running = data.months.find((m) => m.running);
  const hasData = data.months.some((m) => m.total > 0);
  const folded = b.rest;
  const seriesKeys = useMemo(() => new Set(series.map((x) => x.key)), [series]);
  const active = resolveActive(hl.active, seriesKeys);
  return (
    <Card>
      <CardHeading icon={BarChart3} kind="bank" title="Spending per month" />
      <CardContent className="flex flex-col gap-3 lg:flex-1">
        {!hasData ? <EmptyState icon={BarChart3} title="No spending in this period" /> : (
          <ChartFrame
            config={config}
            label={`Spending per month for the last ${data.months.length} months, stacked by category.`}
            rows={chartRows}
            columns={[{ key: "label", label: "Month" }, ...series.map((s) => ({ key: s.key, label: s.label, numeric: true, format: (v: unknown) => amount(Number(v)) })), { key: "total", label: "Total", numeric: true, format: (v: unknown) => amount(Number(v)) }]}
            className="lg:flex-1"
            chartClassName="h-[240px] aspect-auto lg:h-auto lg:min-h-[240px] lg:flex-1"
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
                <Bar
                  key={s.key}
                  dataKey={s.key}
                  stackId="m"
                  fill={toneVar(s.tone ?? -1)}
                  stroke="var(--card)"
                  strokeWidth={1}
                  radius={i === series.length - 1 ? chartTheme.bar.radius : 0}
                  {...chartMotion()}
                  animationDuration={240}
                  onMouseEnter={() => hl.setActive(s.key)}
                  onMouseLeave={() => hl.setActive(null)}
                  onClick={() => hl.setActive(hl.active === s.key ? null : s.key)}
                  style={{ cursor: "pointer", transition: "opacity 150ms ease-out" }}
                >
                  {chartRows.map((r) => <Cell key={String(r.month)} fillOpacity={(r.running ? 0.55 : 1) * (active != null && active !== s.key ? SOFT : 1)} />)}
                </Bar>
              ))}
            </BarChart>
          </ChartFrame>
        )}
        <ul className="type-caption flex flex-wrap gap-x-1 gap-y-0.5 text-muted-foreground" aria-label="Legend">
          {series.map((s) => (
            <li
              key={s.key}
              onPointerEnter={() => hl.setActive(s.key)}
              onPointerLeave={() => hl.setActive(null)}
              onFocus={() => hl.setActive(s.key)}
              onBlur={() => hl.setActive(null)}
              style={{ opacity: active != null && active !== s.key ? SOFT : 1 }}
              className="flex items-center transition-opacity duration-150 motion-reduce:transition-none"
            >
              {s.key === "other" ? (
                <button type="button" aria-expanded={otherOpen} onClick={() => setOtherOpen(!otherOpen)} className="flex min-h-7 items-center gap-1.5 rounded-md px-1.5 outline-none hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring">
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(-1) }} aria-hidden="true" />Other ({folded.length})
                  <ChevronDown className={cn("size-3.5 transition-transform duration-150 motion-reduce:transition-none", !otherOpen && "-rotate-90")} aria-hidden="true" />
                </button>
              ) : (
                <CategoryLink categoryId={s.key} className="flex min-h-7 items-center gap-1.5 px-1.5 hover:text-foreground">
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(s.tone ?? -1) }} aria-hidden="true" />{s.label}
                </CategoryLink>
              )}
            </li>
          ))}
        </ul>
        {otherOpen && folded.length > 0 && (
          <ul className="type-caption flex flex-wrap gap-x-1 gap-y-0.5 rounded-lg bg-muted/50 p-1.5 text-muted-foreground" aria-label="Categories in Other">
            {folded.map((f) => (
              <li key={f.key} onPointerEnter={() => hl.setActive(f.key)} onPointerLeave={() => hl.setActive(null)}>
                <CategoryLink categoryId={f.categoryId} className="flex min-h-7 items-center gap-1.5 px-1.5 hover:text-foreground">
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(f.tone ?? -1) }} aria-hidden="true" />{f.name}<span className="tabular-nums">{amount(f.total)}</span>
                </CategoryLink>
              </li>
            ))}
          </ul>
        )}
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
  const [active, setActive] = useState<string | null>(null);
  const [otherOpen, setOtherOpen] = useState(false);
  const hl: Highlight = { active, setActive };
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
        <Refreshing active={spending.isPlaceholderData}><div className="stagger grid grid-cols-1 gap-4 lg:grid-cols-2">
          <CategoryBars data={spending.data} months={months} hl={hl} otherOpen={otherOpen} setOtherOpen={setOtherOpen} />
          <PerMonth data={spending.data} hl={hl} otherOpen={otherOpen} setOtherOpen={setOtherOpen} />
          <NetWorth months={months} />
        </div></Refreshing>
      )}
    </div>
  );
}
