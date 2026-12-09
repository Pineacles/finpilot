"use client";

import { Bar, BarChart, Cell, AreaChart, Area, Line, LineChart, ReferenceLine } from "recharts";
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, StackTooltipContent, Tooltip, XAxis, YAxis, chartTheme, steadyTooltip, chartMotion } from "@/components/fp/chart";
import { amount, amountInt, fullDate } from "@/lib/format";
import { monthLong, monthShort } from "@/lib/plan";
import { balanceDomain, balanceLineType, monthTicks } from "@/lib/dashboard";
import { toneVar } from "@/lib/tone";
import type { ChartConfig } from "@/components/fp/chart";
import { SOFT } from "./stats-const";

// The three Statistics charts. Loaded on demand (see stats-screen.tsx), so the chart library is not
// part of the page's first load.

interface Series { key: string; label: string; tone?: number | null }

export function PerMonthChart({ config, label, chartRows, series, average, active, selectedMonth, onHighlight, onDrill }: {
  config: ChartConfig;
  label: string;
  chartRows: Record<string, string | number | boolean>[];
  series: Series[];
  average: number | null;
  active: string | null;
  selectedMonth: string | null;
  onHighlight: (key: string | null) => void;
  onDrill: (key: string, month: string) => void;
}) {
  return (
  <ChartFrame
    config={config}
    label={label}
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
          onMouseEnter={() => onHighlight(s.key)}
          onMouseLeave={() => onHighlight(null)}
          onClick={(_d: unknown, index: number) => { const r = chartRows[index]; if (r) onDrill(s.key, String(r.month)); }}
          style={{ cursor: "pointer", transition: "opacity 150ms ease-out" }}
        >
          {chartRows.map((r) => (
            <Cell
              key={String(r.month)}
              role="button"
              aria-pressed={selectedMonth === r.month}
              aria-label={`${String(r.longLabel)}, ${s.label}`}
              fillOpacity={(r.running ? 0.55 : 1) * (active != null && active !== s.key ? SOFT : 1) * (selectedMonth && r.month !== selectedMonth ? SOFT : 1)}
            />
          ))}
        </Bar>
      ))}
    </BarChart>
  </ChartFrame>
  );
}

export function DailyChart({ cur, prev, rows, now, then, today }: {
  cur: { month: string };
  prev: { month: string };
  rows: { day: number; current: number | null; previous: number | null }[];
  now: number;
  then: number;
  today: number;
}) {
  return (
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

export function NetWorthChart({ rows, scale, stroke, long, resolution, onReset }: {
  rows: { date: string; net_worth: number }[];
  scale: { domain: [number, number]; ticks: number[] };
  stroke: string;
  long: boolean;
  resolution: string | undefined;
  onReset: () => void;
}) {
  return (
    <ChartFrame
      config={{ net_worth: { label: "Net worth", color: stroke } }}
      label={`Net worth from ${rows[0].date} to ${rows[rows.length - 1].date}, from ${amountInt(rows[0].net_worth)} to ${amountInt(rows[rows.length - 1].net_worth)} CHF.`}
      rows={rows}
      columns={[{ key: "date", label: "Date" }, { key: "net_worth", label: "Net worth (CHF)", numeric: true, format: (v) => amount(Number(v)) }]}
      chartClassName="h-[240px] aspect-auto md:h-[280px]"
      onDoubleClick={onReset}
    >
      <AreaChart data={rows} margin={chartTheme.margin} accessibilityLayer>
        <AreaGradient id="nw" color={stroke} />
        <CartesianGrid {...chartTheme.grid} />
        <XAxis dataKey="date" {...chartTheme.xAxis} minTickGap={40} ticks={long ? monthTicks(rows.map((r) => r.date)) : undefined} tickFormatter={(d: string) => long ? monthShort(d.slice(0, 7)) : `${d.slice(8, 10)}.${d.slice(5, 7)}.`} />
        <YAxis {...chartTheme.yAxis} domain={[balanceDomain(rows.map((r) => r.net_worth))[0], scale.domain[1]]} ticks={scale.ticks.filter((t) => t >= balanceDomain(rows.map((r) => r.net_worth))[0])} width={52} />
        <MoneyTooltip data={rows} dataKey="net_worth" xKey="date" formatLabel={(d) => fullDate(String(d))} />
        <Area dataKey="net_worth" type={balanceLineType(resolution)} stroke={stroke} strokeWidth={2.25} fill="url(#nw)" dot={false} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
      </AreaChart>
    </ChartFrame>
  );
}
