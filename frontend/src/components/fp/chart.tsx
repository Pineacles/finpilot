"use client";

import { useId, useState, useSyncExternalStore } from "react";
import { Area, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { Table2, BarChart3 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { amount, amountInt, signed } from "@/lib/format";
import { cn } from "@/lib/utils";

// Chart theme for recharts through shadcn Chart (DESIGN.md section 9). Charts take colours from
// the tokens (var(--chart-N)) via ChartConfig, never hard-coded hex. Text in charts wears text
// tokens, never a series colour.

export type { ChartConfig };

/** Ready-made props. Spread them on the matching recharts element. */
export const chartTheme = {
  margin: { top: 8, right: 8, bottom: 0, left: 0 },
  grid: { vertical: false, strokeDasharray: "3 4", stroke: "var(--border)" },
  xAxis: { tickLine: false, axisLine: false, tickMargin: 8, tick: { fontSize: 11 } },
  yAxis: {
    tickLine: false,
    axisLine: false,
    width: 48,
    tickCount: 4,
    tick: { fontSize: 11 },
    tickFormatter: (v: number) => amountInt(v),
  },
  line: { strokeWidth: 2.25, type: "monotone" as const, dot: false },
  activeDot: { r: 4.5, strokeWidth: 2.5, stroke: "var(--card)" },
  cursor: { stroke: "var(--foreground)", strokeOpacity: 0.25, strokeDasharray: "4 4" },
  bar: { radius: [5, 5, 0, 0] as [number, number, number, number] },
  barHorizontal: { radius: [0, 7, 7, 0] as [number, number, number, number] },
} as const;

/** Recharts animation must be off under reduced motion. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}

/** Vertical gradient for area fills. Place inside the chart as <defs>. Default: series colour at 24% to 0%.
 *  Pass `strong` for category and holding areas (38% at the top, 10% at 65%, 0 at the base). */
export function AreaGradient({ id, color, strong = false }: { id: string; color: string; strong?: boolean }) {
  return (
    <defs>
      <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stopColor={color} stopOpacity={strong ? 0.38 : 0.24} />
        {strong && <stop offset="65%" stopColor={color} stopOpacity={0.1} />}
        <stop offset="100%" stopColor={color} stopOpacity={0} />
      </linearGradient>
    </defs>
  );
}

/** Dot renderer for `dot={...}` that shows only the last point ("the last point always shows a dot"). */
export function lastPointDot(lastIndex: number, color: string) {
  function LastPointDot(props: { cx?: number; cy?: number; index?: number }) {
    if (props.index !== lastIndex || props.cx == null || props.cy == null) return <g />;
    return <circle cx={props.cx} cy={props.cy} r={4.5} fill={color} stroke="var(--card)" strokeWidth={2.5} />;
  }
  return LastPointDot;
}

interface TooltipPayloadItem {
  value?: number | string;
  payload?: Record<string, unknown>;
}

export interface MoneyTooltipProps {
  /** The chart data, used to find the previous point. */
  data: ReadonlyArray<Record<string, unknown>>;
  /** Key of the plotted value in each data row. */
  dataKey: string;
  /** Key of the x value in each data row. */
  xKey: string;
  /** Formats the x value for the tooltip title (the period). */
  formatLabel?: (x: unknown) => string;
  currency?: string;
}

/** Tooltip content: the period, the amount with CHF in body weight 600, and the change vs the
 *  previous point in gain or loss. Glass-strong, radius 12. Use as `<Tooltip content={<MoneyTooltipContent ... />} />`. */
export function MoneyTooltipContent({
  data,
  dataKey,
  xKey,
  formatLabel = String,
  currency = "CHF",
  active,
  payload,
}: MoneyTooltipProps & { active?: boolean; payload?: TooltipPayloadItem[] }) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  const value = Number(payload[0].value);
  if (!row || Number.isNaN(value)) return null;
  const i = data.indexOf(row);
  const prev = i > 0 ? Number(data[i - 1][dataKey]) : undefined;
  const change = prev !== undefined && !Number.isNaN(prev) ? value - prev : undefined;
  return (
    <div className="glass glass-strong grid gap-1 rounded-lg px-2.5 py-2">
      <div className="type-caption text-muted-foreground">{formatLabel(row[xKey])}</div>
      <div className="type-body font-semibold tabular-nums text-foreground">
        <span className="mr-1 text-muted-foreground">{currency}</span>
        {amount(value)}
      </div>
      {change !== undefined && (
        <div className={cn("type-caption tabular-nums", change > 0 ? "text-gain" : change < 0 ? "text-loss" : "text-muted-foreground")}>
          {signed(change)}
        </div>
      )}
    </div>
  );
}

/** Tooltip element with the dashed cursor and the money content. */
export function MoneyTooltip(props: MoneyTooltipProps) {
  return <Tooltip cursor={chartTheme.cursor} content={<MoneyTooltipContent {...props} />} />;
}

export interface TableColumn<Row> {
  key: keyof Row & string;
  label: string;
  /** Cell text. Default: the value as a string. */
  format?: (value: Row[keyof Row & string], row: Row) => string;
  /** Right-align numbers. */
  numeric?: boolean;
}

export interface ChartFrameProps<Row extends Record<string, unknown>> {
  /** Series colours and labels, from var(--chart-N). */
  config: ChartConfig;
  /** One sentence summary for screen readers: what the chart shows and its range. */
  label: string;
  /** The same data as a table, for the "Show as table" toggle. */
  columns: ReadonlyArray<TableColumn<Row>>;
  rows: ReadonlyArray<Row>;
  /** The recharts chart element (AreaChart, BarChart ...). */
  children: React.ComponentProps<typeof ChartContainer>["children"];
  className?: string;
  /** Tailwind height/aspect class for the chart area. Default h-[220px]. */
  chartClassName?: string;
}

/** Wraps a recharts chart: role="img" with an aria-label summary, and a Show as table toggle that
 *  swaps in a shadcn Table of the same data. */
export function ChartFrame<Row extends Record<string, unknown>>({
  config,
  label,
  columns,
  rows,
  children,
  className,
  chartClassName = "h-[220px] aspect-auto",
}: ChartFrameProps<Row>) {
  const [asTable, setAsTable] = useState(false);
  const tableId = useId();
  return (
    <div className={cn("flex flex-col gap-2", className)}>
      {asTable ? (
        <div id={tableId} className="max-h-[320px] overflow-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                {columns.map((c) => (
                  <TableHead key={c.key} className={cn(c.numeric && "text-right")}>
                    {c.label}
                  </TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((r, i) => (
                <TableRow key={i}>
                  {columns.map((c) => (
                    <TableCell key={c.key} className={cn(c.numeric && "text-right tabular-nums")}>
                      {c.format ? c.format(r[c.key], r) : String(r[c.key] ?? "")}
                    </TableCell>
                  ))}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <ChartContainer config={config} role="img" aria-label={label} className={chartClassName}>
          {children}
        </ChartContainer>
      )}
      <div className="flex justify-end">
        <Button variant="ghost" size="sm" aria-pressed={asTable} aria-controls={asTable ? tableId : undefined} onClick={() => setAsTable((v) => !v)}>
          {asTable ? <BarChart3 data-icon="inline-start" aria-hidden="true" /> : <Table2 data-icon="inline-start" aria-hidden="true" />}
          {asTable ? "Show as chart" : "Show as table"}
        </Button>
      </div>
    </div>
  );
}

// Re-exports so screens import everything chart-related from one place.
export { Area, CartesianGrid, XAxis, YAxis };
