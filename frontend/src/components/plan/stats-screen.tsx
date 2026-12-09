"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { AnimatePresence, motion } from "motion/react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Bar, BarChart, Cell, AreaChart, Area, Line, LineChart, ReferenceLine } from "recharts";
import { ArrowUpRight, BarChart3, ChevronDown, PieChart, Scale, Store, Table2, TrendingUp, X } from "lucide-react";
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
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, StackTooltipContent, Tooltip, XAxis, YAxis, ZoomControls, useZoom, chartTheme, steadyTooltip, trendStroke, chartMotion, useReducedMotion } from "@/components/fp/chart";
import { screensApi } from "@/lib/api";
import { amount, amountInt, fullDate } from "@/lib/format";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { monthLong, monthShort, stackMonths } from "@/lib/plan";
import { breakdown, categorySeries, resolveActive, type BreakdownRow } from "@/lib/category-averages";
import { Strip } from "@/components/plan/averages-screen";
import { useCountUpText } from "@/hooks/use-count-up";
import { niceScale, rangeTrend } from "@/lib/portfolio";
import { balanceDomain, balanceLineType, monthTicks } from "@/lib/dashboard";
import { toneVar } from "@/lib/tone";
import { dailyRows, insights, paceInsight } from "@/lib/stats-insights";
import { categoryInfo, categoryTrend, monthsFor, parseSelection, trendAverage, type Period, type StatsSelection } from "@/lib/stats-select";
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

type Months = Period;
const DAYS: Record<Months, number> = { "3": 92, "6": 183, "12": 365 };
type SpendingData = NonNullable<ReturnType<typeof useSpending>["data"]>;
interface Highlight { active: string | null; setActive: (key: string | null) => void }
interface Select { sel: StatsSelection; setSel: (patch: Partial<StatsSelection>) => void }

const monthTitle = (month: string) => `${monthLong(month)} ${month.slice(0, 4)}`;

/** "June 2026 ×": what the card is narrowed to, and the way back. Grows in and out with the motion tokens. */
function SelectionChip({ label, onClear, children }: { label: string; onClear: () => void; children?: React.ReactNode }) {
  const reduced = useReducedMotion();
  return (
    <motion.span
      layout={!reduced}
      initial={reduced ? false : { opacity: 0, scale: 0.92 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.92 }}
      transition={{ duration: reduced ? 0 : FAST, ease: "easeOut" }}
      className="inline-flex items-center gap-1"
    >
      <button
        type="button"
        onClick={onClear}
        aria-label={`${label}: show everything again`}
        className="press inline-flex h-11 items-center gap-1.5 rounded-full bg-primary/12 px-3 text-[13px] font-semibold text-primary outline-none hover:bg-primary/18 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring md:h-8"
      >
        {label}
        <X className="size-3.5" aria-hidden="true" />
      </button>
      {children}
    </motion.span>
  );
}

function BreakdownItem({ row, max, hl, child, selected, onSelect, trend }: { row: BreakdownRow; max: number; hl: Highlight; child?: boolean; selected: boolean; onSelect: () => void; trend?: { series: number[]; labels: string[] } }) {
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
        (on || selected) && "bg-muted/80",
        selected && "ring-1 ring-primary/40",
        "hover:bg-muted/60 focus-within:bg-muted/80",
        child && "ml-4",
      )}
    >
      <span className="col-start-1 row-start-1 flex min-w-0 items-center gap-2 text-[13.5px] md:col-auto md:row-auto">
        <span className="tone-dot" style={{ ["--tone" as string]: color }} aria-hidden="true" />
        {/* The button stretches over the whole row, so a tap anywhere shows this category's months. */}
        <button
          type="button"
          aria-pressed={selected}
          onClick={onSelect}
          title={selected ? `${row.name}: show every category` : `${row.name}: show its months`}
          className="truncate text-left outline-none after:absolute after:inset-0 after:rounded-lg after:content-[''] focus-visible:after:outline-2 focus-visible:after:outline-solid focus-visible:after:outline-ring"
        >
          {row.name}
        </button>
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
      <span className="col-start-2 row-start-1 flex items-center justify-end gap-3 md:col-auto md:row-auto">
        {trend && trend.series.length > 1 && <Strip series={trend.series} labels={trend.labels} color={color} className="hidden h-5 w-16 md:flex" />}
        <span className="flex min-w-[84px] flex-col items-end">
          <span className="text-[14px] font-[640] tabular-nums"><Tween value={row.total} /></span>
          <span className="type-caption tabular-nums text-muted-foreground">{row.share.toFixed(1)} %</span>
        </span>
      </span>
    </li>
  );
}

function CategoryBars({ data, months, hl, otherOpen, setOtherOpen, sel, setSel }: { data: SpendingData; months: Months; hl: Highlight; otherOpen: boolean; setOtherOpen: (v: boolean) => void } & Select) {
  const [asTable, setAsTable] = useState(false);
  const reduced = useReducedMotion();
  // A selected month narrows the list to that month; the rest of the page keeps the whole period.
  const view = useMemo(() => monthsFor(data.months, sel.month), [data, sel.month]);
  const single = view.length === 1 && data.months.length > 1;
  const cur = view[view.length - 1];
  const first = view[0];
  const b = useMemo(() => breakdown(view, TOP_ROWS), [view]);
  const pick = (key: string) => setSel({ category: sel.category === key ? null : key });
  // Each row's strip shows the category over the whole period, whichever month is picked.
  const trendLabels = useMemo(() => data.months.map((m) => m.month), [data.months]);
  const trendOf = (key: string) => ({ series: categorySeries(data.months, new Set([key])), labels: trendLabels });
  const max = Math.max(1, ...[...b.head, ...(b.other ? [b.other] : [])].map((r) => r.total));
  const rowsAll = [...b.head, ...b.rest];
  const period = single ? `${monthTitle(cur.month)}${cur.running ? " (running)" : ""}` : `${monthLong(first.month)} to ${monthLong(cur.month)}${cur.running ? " (running)" : ""}`;
  const shown = new Set([...b.head.map((r) => r.key), ...(b.other ? ["other"] : []), ...(otherOpen ? b.rest.map((r) => r.key) : [])]);
  const effective: Highlight = { active: resolveActive(hl.active, shown), setActive: hl.setActive };
  return (
    <Card>
      <CardHeading
        icon={PieChart}
        kind="bank"
        title="Spending by category"
        description={single ? period : `Last ${months} months, ${period}`}
        action={
          <div className="flex items-center gap-1">
            <AnimatePresence initial={false}>
              {single && <SelectionChip key="month" label={monthTitle(cur.month)} onClear={() => setSel({ month: null })} />}
            </AnimatePresence>
            <Button variant="ghost" size="sm" className="max-sm:min-w-11" nativeButton={false} render={<Link href="/stats/merchants" />}><Store data-icon="inline-start" aria-hidden="true" /><span className="max-sm:sr-only">Merchants</span></Button>
            <Button variant="ghost" size="sm" className="max-sm:min-w-11" nativeButton={false} render={<Link href="/averages" />}><Scale data-icon="inline-start" aria-hidden="true" /><span className="max-sm:sr-only">Averages</span></Button>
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
            {b.head.map((r) => <BreakdownItem key={r.key} row={r} max={max} hl={effective} selected={sel.category === r.key} onSelect={() => pick(r.key)} trend={trendOf(r.key)} />)}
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
                    className="col-start-1 row-start-1 -my-2 -ml-1 flex min-h-11 min-w-0 items-center gap-1.5 rounded-md px-1 text-left md:col-auto md:row-auto text-[13.5px] outline-none hover:bg-muted focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring"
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
                        {b.rest.map((r) => <BreakdownItem key={r.key} row={r} max={max} hl={effective} child selected={sel.category === r.key} onSelect={() => pick(r.key)} trend={trendOf(r.key)} />)}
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
          <p className="type-caption text-muted-foreground">Pick a category to see its months.</p>
          <Button variant="ghost" size="sm" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}><Table2 data-icon="inline-start" aria-hidden="true" />{asTable ? "Show as chart" : "Show as table"}</Button>
        </div>
      </CardContent>
    </Card>
  );
}

/** A few sentences about the loaded months; the ones about one category narrow the page to it. */
function InsightStrip({ data, sel, setSel }: { data: SpendingData } & Select) {
  const pace = useQuery({ queryKey: ["month-pace"], queryFn: screensApi.monthPace, staleTime: 60_000 });
  const list = useMemo(() => {
    const p = pace.data ? paceInsight(pace.data) : null;
    return [...(p ? [p] : []), ...insights(data.months)];
  }, [data, pace.data]);
  if (list.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-2" aria-label="What stands out">
      {list.map((i) => {
        const tone = i.tone === "loss" ? "text-loss" : i.tone === "gain" ? "text-gain" : "text-foreground";
        const on = i.categoryKey != null && sel.category === i.categoryKey;
        return (
          <li key={i.kind}>
            {i.categoryKey ? (
              <button
                type="button"
                aria-pressed={on}
                onClick={() => setSel({ category: on ? null : i.categoryKey })}
                className={cn("press inline-flex min-h-11 items-center rounded-full border border-border bg-card px-4 text-[13px] font-semibold outline-none hover:bg-muted focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring md:min-h-9", tone, on && "border-primary")}
              >
                {i.text}
              </button>
            ) : (
              <span className={cn("inline-flex min-h-11 items-center rounded-full border border-border bg-card px-4 text-[13px] font-semibold md:min-h-9", tone)}>{i.text}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function useSpending(n: number) {
  return useQuery({ queryKey: ["spending-by-month", n], queryFn: () => screensApi.spendingByMonth(n, "category"), placeholderData: keepPreviousData });
}

function PerMonth({ data, hl, otherOpen, setOtherOpen, sel, setSel }: { data: SpendingData; hl: Highlight; otherOpen: boolean; setOtherOpen: (v: boolean) => void } & Select) {
  const b = useMemo(() => breakdown(data.months, TOP_ROWS), [data]);
  const stacked = useMemo(() => stackMonths(data.months, TOP_ROWS, b.head.map((r) => r.key)), [data, b]);
  // One category picked: its own trend replaces the stack, with its average as a line.
  const info = useMemo(() => (sel.category ? categoryInfo(data.months, sel.category) : null), [data, sel.category]);
  const trend = useMemo(() => (info && sel.category ? categoryTrend(data.months, sel.category) : null), [data, info, sel.category]);
  const average = trend ? trendAverage(trend) : null;
  const series = useMemo(() => (info && trend ? [{ key: "picked", label: info.name, tone: info.tone }] : stacked.series), [info, trend, stacked.series]);
  const rows = useMemo(
    () => (trend ? trend.map((t) => ({ month: t.month, running: t.running, total: t.value, picked: t.value })) : stacked.rows),
    [trend, stacked.rows],
  );
  // Memoised so the chart keeps stable props (and does not restart its animation) when only hover or selection state changes.
  const config = useMemo(() => Object.fromEntries(series.map((s) => [s.key, { label: s.label, color: toneVar(s.tone ?? -1) }])), [series]);
  const chartRows: Record<string, string | number | boolean>[] = useMemo(
    () => rows.map((r) => ({ ...r, label: monthShort(r.month), longLabel: `${monthLong(r.month)} ${r.month.slice(0, 4)}` })),
    [rows],
  );
  const running = data.months.find((m) => m.running);
  const hasData = trend ? trend.some((t) => t.value > 0) : data.months.some((m) => m.total > 0);
  const monthDim = (month: unknown) => (sel.month && month !== sel.month ? SOFT : 1);
  const pickMonth = (month: string) => setSel({ month: sel.month === month ? null : month });
  // A segment tap drills in place: that category's months, with the tapped month kept. Other opens its list instead.
  const drillSegment = (key: string, month: string) => {
    if (key === "other") { setOtherOpen(true); pickMonth(month); return; }
    if (key === "picked") { pickMonth(month); return; }
    setSel({ category: key, month });
  };
  const reduced = useReducedMotion();
  const folded = b.rest;
  const seriesKeys = useMemo(() => new Set(series.map((x) => x.key)), [series]);
  const active = resolveActive(hl.active, seriesKeys);
  return (
    <Card>
      <CardHeading
        icon={BarChart3}
        kind="bank"
        title="Spending per month"
        description={info && average != null ? `${info.name}, average ${amount(average)} a month` : undefined}
        action={
          <AnimatePresence initial={false}>
            {info && (
              <SelectionChip key="cat" label={info.name} onClear={() => setSel({ category: null })}>
                {info.categoryId && (
                  <Button variant="ghost" size="icon-sm" nativeButton={false} render={<Link href={`/categories/${info.categoryId}`} />} aria-label={`Open ${info.name}`}>
                    <ArrowUpRight aria-hidden="true" />
                  </Button>
                )}
              </SelectionChip>
            )}
          </AnimatePresence>
        }
      />
      <CardContent className="flex flex-col gap-3 lg:flex-1">
        {!hasData ? <EmptyState icon={BarChart3} title="No spending in this period" /> : (
          <ChartFrame
            config={config}
            label={info ? `${info.name} per month for the last ${data.months.length} months.` : `Spending per month for the last ${data.months.length} months, stacked by category.`}
            rows={chartRows}
            columns={[{ key: "label", label: "Month" }, ...series.map((s) => ({ key: s.key, label: s.label, numeric: true, format: (v: unknown) => amount(Number(v)) })), { key: "total", label: "Total", numeric: true, format: (v: unknown) => amount(Number(v)) }]}
            className="lg:flex-1"
            chartClassName="h-[240px] aspect-auto lg:h-auto lg:min-h-[240px] lg:flex-1"
          >
            <BarChart data={chartRows} margin={chartTheme.margin} accessibilityLayer>
              <CartesianGrid {...chartTheme.grid} />
              <XAxis dataKey="label" {...chartTheme.xAxis} />
              <YAxis {...chartTheme.yAxis} />
              {average != null && average > 0 && <ReferenceLine y={average} stroke="var(--foreground)" strokeOpacity={0.45} strokeDasharray="4 4" />}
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
                  onClick={(_d: unknown, index: number) => { const r = chartRows[index]; if (r) drillSegment(s.key, String(r.month)); }}
                  style={{ cursor: "pointer", transition: "opacity 150ms ease-out" }}
                >
                  {chartRows.map((r) => (
                    <Cell
                      key={String(r.month)}
                      role="button"
                      aria-pressed={sel.month === r.month}
                      aria-label={`${String(r.longLabel)}, ${s.label}`}
                      fillOpacity={(r.running ? 0.55 : 1) * (active != null && active !== s.key ? SOFT : 1) * monthDim(r.month)}
                    />
                  ))}
                </Bar>
              ))}
            </BarChart>
          </ChartFrame>
        )}
        {hasData && (
          <div role="group" aria-label="Pick a month" className="flex flex-wrap gap-1">
            {chartRows.map((r) => {
              const on = sel.month === r.month;
              return (
                <button
                  key={String(r.month)}
                  type="button"
                  aria-pressed={on}
                  aria-label={String(r.longLabel)}
                  onClick={() => pickMonth(String(r.month))}
                  className={cn(
                    "press h-11 min-w-11 rounded-full px-3 text-[13px] font-semibold outline-none transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring motion-reduce:transition-none md:h-8",
                    on ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                  style={{ transitionDuration: reduced ? "0ms" : undefined }}
                >
                  {String(r.label)}
                </button>
              );
            })}
          </div>
        )}
        <ul className={cn("type-caption flex flex-wrap gap-x-1 gap-y-0.5 text-muted-foreground", info && "hidden")} aria-label="Legend">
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
                <button type="button" aria-expanded={otherOpen} onClick={() => setOtherOpen(!otherOpen)} className="flex min-h-11 items-center gap-1.5 rounded-md px-1.5 md:min-h-7 outline-none hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring">
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(-1) }} aria-hidden="true" />Other ({folded.length})
                  <ChevronDown className={cn("size-3.5 transition-transform duration-150 motion-reduce:transition-none", !otherOpen && "-rotate-90")} aria-hidden="true" />
                </button>
              ) : (
                <button type="button" aria-pressed={sel.category === s.key} onClick={() => setSel({ category: sel.category === s.key ? null : s.key })} className="flex min-h-11 items-center gap-1.5 rounded-md px-1.5 md:min-h-7 outline-none hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring" title={`${s.label}: show its months`}>
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(s.tone ?? -1) }} aria-hidden="true" />{s.label}
                </button>
              )}
            </li>
          ))}
        </ul>
        {otherOpen && folded.length > 0 && (
          <ul className="type-caption flex flex-wrap gap-x-1 gap-y-0.5 rounded-lg bg-muted/50 p-1.5 text-muted-foreground" aria-label="Categories in Other">
            {folded.map((f) => (
              <li key={f.key} onPointerEnter={() => hl.setActive(f.key)} onPointerLeave={() => hl.setActive(null)}>
                <button type="button" onClick={() => setSel({ category: f.key })} className="flex min-h-11 items-center gap-1.5 rounded-md px-1.5 md:min-h-7 outline-none hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring" title={`${f.name}: show its months`}>
                  <span className="size-2.5 rounded-sm" style={{ background: toneVar(f.tone ?? -1) }} aria-hidden="true" />{f.name}<span className="tabular-nums">{amount(f.total)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {running && !trend && <p className="type-caption text-muted-foreground">{monthLong(running.month)} is still running, shown lighter.</p>}
      </CardContent>
    </Card>
  );
}

/** Running spending by day: this month's line against last month's, so the gap reads at a glance. The
 *  tooltip is shared (both months at the hovered day); arrow keys step through the days. */
function MonthVersusLast() {
  const q = useQuery({ queryKey: ["daily-spending"], queryFn: screensApi.dailySpending, staleTime: 60_000 });
  const rows = useMemo(() => (q.data ? dailyRows(q.data.current, q.data.previous) : []), [q.data]);
  if (q.isLoading) return <Card className="lg:col-span-2"><CardContent><LoadingBlock><Skeleton className="h-[260px]" /></LoadingBlock></CardContent></Card>;
  if (q.isError || !q.data) return null;
  const cur = q.data.current;
  const prev = q.data.previous;
  if (!cur.points.some((p) => p.total > 0) && !prev.points.some((p) => p.total > 0)) return null;
  const today = cur.points.length;
  const now = cur.points[today - 1]?.total ?? 0;
  const then = prev.points[Math.min(today, prev.points.length) - 1]?.total ?? 0;
  const gap = now - then;
  return (
    <Card className="lg:col-span-2">
      <CardHeading icon={TrendingUp} title={`${monthLong(cur.month)} against ${monthLong(prev.month)}`} />
      <CardContent className="flex flex-col gap-3">
        <p className="type-meta text-muted-foreground">
          {then > 0 ? `By day ${today} you have spent ${amount(now)}, ${amount(Math.abs(gap))} ${gap > 0 ? "more" : gap < 0 ? "less" : "the same"} than by the same day last month.` : `By day ${today} you have spent ${amount(now)}.`}
        </p>
        <ChartFrame
          config={{ current: { label: monthLong(cur.month), color: "var(--primary)" }, previous: { label: monthLong(prev.month), color: "var(--muted-foreground)" } }}
          label={`Running spending by day of the month: ${monthLong(cur.month)} is ${amount(now)} by day ${today}, ${monthLong(prev.month)} was ${amount(then)} by the same day.`}
          rows={rows}
          columns={[
            { key: "day", label: "Day" },
            { key: "current", label: `${monthLong(cur.month)} (CHF)`, numeric: true, format: (v) => (v == null ? "" : amount(Number(v))) },
            { key: "previous", label: `${monthLong(prev.month)} (CHF)`, numeric: true, format: (v) => (v == null ? "" : amount(Number(v))) },
          ]}
          chartClassName="h-[220px] aspect-auto md:h-[260px]"
        >
          <LineChart data={rows} margin={chartTheme.margin} accessibilityLayer>
            <CartesianGrid {...chartTheme.grid} />
            <XAxis dataKey="day" {...chartTheme.xAxis} interval="preserveStartEnd" minTickGap={24} />
            <YAxis {...chartTheme.yAxis} width={52} />
            <Tooltip cursor={chartTheme.cursor} {...steadyTooltip} content={<DailyTooltip cur={monthLong(cur.month)} prev={monthLong(prev.month)} />} />
            <Line dataKey="previous" stroke="var(--muted-foreground)" strokeWidth={2} strokeDasharray="5 4" dot={false} activeDot={{ ...chartTheme.activeDot, fill: "var(--muted-foreground)" }} type="stepAfter" {...chartMotion()} />
            <Line dataKey="current" stroke="var(--primary)" strokeWidth={2.5} dot={false} activeDot={{ ...chartTheme.activeDot, fill: "var(--primary)" }} type="stepAfter" {...chartMotion()} />
          </LineChart>
        </ChartFrame>
        <p className="type-caption flex flex-wrap gap-x-4 text-muted-foreground">
          <span className="inline-flex items-center gap-1.5"><span className="h-0.5 w-5 rounded-full bg-primary" aria-hidden="true" />{monthLong(cur.month)}</span>
          <span className="inline-flex items-center gap-1.5"><span className="w-5 border-t-2 border-dashed border-muted-foreground" aria-hidden="true" />{monthLong(prev.month)}</span>
        </p>
      </CardContent>
    </Card>
  );
}

function DailyTooltip({ cur, prev, active, payload }: { cur: string; prev: string; active?: boolean; payload?: { payload?: { day: number; current: number | null; previous: number | null } }[] }) {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return (
    <div className="glass glass-strong grid min-w-[180px] gap-1.5 rounded-xl px-3 py-2.5">
      <span className="type-caption text-muted-foreground">Day {row.day}</span>
      {([[cur, row.current], [prev, row.previous]] as const).map(([name, v]) => v != null && (
        <div key={name} className="flex items-baseline justify-between gap-4 type-caption">
          <span className="text-muted-foreground">{name}</span>
          <span className="font-semibold tabular-nums text-foreground">{amount(v)}</span>
        </div>
      ))}
    </div>
  );
}

function NetWorth({ months }: { months: Months }) {
  const q = useQuery({ queryKey: ["net-worth", months], queryFn: () => screensApi.netWorth(DAYS[months]), placeholderData: keepPreviousData });
  const all = useMemo(() => (q.data?.points ?? []).map((p) => ({ date: p.date, net_worth: p.net_worth })), [q.data]);
  const zoom = useZoom(all.length);
  const { reset } = zoom;
  const firstDay = all[0]?.date;
  useEffect(() => reset(), [months, firstDay, reset]);
  const rows = useMemo(() => (zoom.enabled && months !== "3" ? all.slice(zoom.start, zoom.end + 1) : all), [all, zoom.enabled, zoom.start, zoom.end, months]);
  const scale = useMemo(() => niceScale([0, ...rows.map((r) => r.net_worth)]), [rows]);
  const first = q.data?.first_snapshot;
  const long = months !== "3";
  // A link with #net-worth lands here once the page has its data (the card does not exist before).
  const loaded = !q.isLoading;
  useEffect(() => {
    if (loaded && window.location.hash === "#net-worth") document.getElementById("net-worth")?.scrollIntoView({ block: "start" });
  }, [loaded]);
  const stroke = trendStroke(rangeTrend(rows.map((r) => r.net_worth)));
  return (
    <Card id="net-worth" className="scroll-mt-20 lg:col-span-2">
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
              onDoubleClick={zoom.reset}
            >
              <AreaChart data={rows} margin={chartTheme.margin} accessibilityLayer>
                <AreaGradient id="nw" color={stroke} />
                <CartesianGrid {...chartTheme.grid} />
                <XAxis dataKey="date" {...chartTheme.xAxis} minTickGap={40} ticks={long ? monthTicks(rows.map((r) => r.date)) : undefined} tickFormatter={(d: string) => long ? monthShort(d.slice(0, 7)) : `${d.slice(8, 10)}.${d.slice(5, 7)}.`} />
                <YAxis {...chartTheme.yAxis} domain={[balanceDomain(rows.map((r) => r.net_worth))[0], scale.domain[1]]} ticks={scale.ticks.filter((t) => t >= balanceDomain(rows.map((r) => r.net_worth))[0])} width={52} />
                <MoneyTooltip data={rows} dataKey="net_worth" xKey="date" formatLabel={(d) => fullDate(String(d))} />
                <Area dataKey="net_worth" type={balanceLineType(q.data?.resolution)} stroke={stroke} strokeWidth={2.25} fill="url(#nw)" dot={false} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
              </AreaChart>
            </ChartFrame>
            {long && <ZoomControls zoom={zoom} count={all.length} label={(i) => fullDate(all[i]?.date ?? "")} />}
            {first && rows[0].date < first && <p className="type-caption text-muted-foreground">The portfolio counts as 0 before {first}, the day of its first snapshot, so the line before that date shows bank and card only.</p>}
          </>
        )}
      </CardContent>
    </Card>
  );
}

export function StatsScreen() {
  // The period, the picked month and the picked category live in the URL: a link or a reload keeps them.
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const sel = useMemo(() => parseSelection((k) => sp.get(k)), [sp]);
  const setSel = useCallback((patch: Partial<StatsSelection>) => {
    const next = new URLSearchParams(window.location.search);
    const names = { period: "period", month: "month", category: "cat" } as const;
    for (const [key, value] of Object.entries(patch) as [keyof StatsSelection, string | null][]) {
      if (value == null || value === "" || (key === "period" && value === "6")) next.delete(names[key]);
      else next.set(names[key], value);
    }
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [pathname, router]);
  const months = sel.period;
  const spending = useSpending(Number(months));
  const [active, setActive] = useState<string | null>(null);
  const [otherOpen, setOtherOpen] = useState(false);
  const hl: Highlight = { active, setActive };
  return (
    <div className="flex flex-col gap-4">
      <PageActions>
        <SegmentedControl<Months> aria-label="Period" value={months} onValueChange={(p) => setSel({ period: p })} options={[{ value: "3", label: "3M" }, { value: "6", label: "6M" }, { value: "12", label: "12M" }]} />
      </PageActions>
      {spending.isLoading ? (
        <StatsSkeleton />
      ) : spending.isError || !spending.data ? (
        <ErrorState title="Spending could not be loaded" onRetry={() => spending.refetch()} />
      ) : (
        <Refreshing active={spending.isPlaceholderData} className="flex flex-col gap-4"><InsightStrip data={spending.data} sel={sel} setSel={setSel} /><div className="stagger grid grid-cols-1 gap-4 lg:grid-cols-2">
          <CategoryBars data={spending.data} months={months} hl={hl} otherOpen={otherOpen} setOtherOpen={setOtherOpen} sel={sel} setSel={setSel} />
          <PerMonth data={spending.data} hl={hl} otherOpen={otherOpen} setOtherOpen={setOtherOpen} sel={sel} setSel={setSel} />
          <MonthVersusLast />
          <NetWorth months={months} />
        </div></Refreshing>
      )}
    </div>
  );
}
