"use client";

import { useCallback, useId, useState, useSyncExternalStore } from "react";
import { Area, CartesianGrid, Tooltip, XAxis, YAxis } from "recharts";
import { Table2, BarChart3 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ChartContainer, type ChartConfig } from "@/components/ui/chart";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { amount, amountInt, pct, signed } from "@/lib/format";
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
  activeDot: { r: 5, strokeWidth: 2.5, stroke: "var(--card)" },
  /** One solid hairline that snaps to the nearest point (the crosshair). */
  cursor: { stroke: "var(--foreground)", strokeOpacity: 0.38, strokeWidth: 1 },
  /** Bars: a soft band behind the hovered month. */
  barCursor: { fill: "var(--foreground)", fillOpacity: 0.05 },
  bar: { radius: [5, 5, 0, 0] as [number, number, number, number] },
  barHorizontal: { radius: [0, 7, 7, 0] as [number, number, number, number] },
} as const;

/** Colour of a value line over the shown range: green when it ends higher than it started, red when
 *  lower, the accent when flat. */
export function trendStroke(trend: "gain" | "loss" | "flat"): string {
  return trend === "gain" ? "var(--gain)" : trend === "loss" ? "var(--loss)" : "var(--primary)";
}

/** Line and bar motion: the line draws in on first show and morphs to the new values when the range
 *  or the data changes (recharts interpolates between the two sets), 520 ms ease-out. Off under
 *  reduced motion. Spread on <Area>, <Line> or <Bar>. */
export function chartMotion(): { isAnimationActive: boolean; animationDuration: number; animationEasing: "ease-out" } {
  const reduced = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return { isAnimationActive: !reduced, animationDuration: 520, animationEasing: "ease-out" };
}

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
        <stop offset="0%" stopColor={color} stopOpacity={strong ? 0.4 : 0.3} />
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
  dataKey?: string | number;
  payload?: Record<string, unknown>;
}

export interface MoneyTooltipProps {
  /** The chart data, used to find the first point of the range. */
  data: ReadonlyArray<Record<string, unknown>>;
  /** Key of the plotted value in each data row. */
  dataKey: string;
  /** Key of the x value in each data row. */
  xKey: string;
  /** Formats the x value for the tooltip title (the date). */
  formatLabel?: (x: unknown) => string;
  currency?: string;
}

/** Tooltip content: the date, the amount (strong) and the change since the start of the shown range
 *  in gain or loss, with its percentage. Fixed width so it never resizes while the pointer moves. */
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
  const first = data.length ? Number(data[0][dataKey]) : NaN;
  const isFirst = data[0] === row;
  const change = !isFirst && !Number.isNaN(first) ? value - first : undefined;
  const fraction = change !== undefined && first > 0 ? change / first : undefined;
  return (
    <div className="glass glass-strong grid min-w-[168px] gap-0.5 rounded-xl px-3 py-2.5">
      <div className="type-caption text-muted-foreground">{formatLabel(row[xKey])}</div>
      <div className="text-[15px] font-[640] tabular-nums text-foreground">
        <span className="mr-1 text-[12px] font-medium text-muted-foreground">{currency}</span>
        {amount(value)}
      </div>
      {change !== undefined && (
        <div className="flex items-baseline gap-1.5 type-caption tabular-nums">
          <span className={cn("font-semibold", change > 0 ? "text-gain" : change < 0 ? "text-loss" : "text-muted-foreground")}>
            {signed(change)}{fraction !== undefined ? ` (${pct(fraction)})` : ""}
          </span>
          <span className="text-muted-foreground">since {formatLabel(data[0][xKey])}</span>
        </div>
      )}
    </div>
  );
}

/** Shared tooltip behaviour: no slide animation, pinned to the top of the plot so it only moves
 *  sideways with the crosshair, never up and down with the line. */
export const steadyTooltip = {
  isAnimationActive: false,
  position: { y: 0 },
  offset: 16,
  allowEscapeViewBox: { x: false, y: true },
  wrapperStyle: { zIndex: 5, pointerEvents: "none" as const },
} as const;

/** Tooltip element with the crosshair and the money content. */
export function MoneyTooltip(props: MoneyTooltipProps) {
  return <Tooltip cursor={chartTheme.cursor} {...steadyTooltip} content={<MoneyTooltipContent {...props} />} />;
}

/** Tooltip for stacked bars: the month, its total, then every series at that month (largest first). */
export function StackTooltipContent({
  series,
  labelKey,
  totalKey = "total",
  note,
  active,
  payload,
}: {
  series: ReadonlyArray<{ key: string; label: string; color: string }>;
  labelKey: string;
  totalKey?: string;
  /** Extra line for a row, e.g. "Still running". */
  note?: (row: Record<string, unknown>) => string | undefined;
  active?: boolean;
  payload?: TooltipPayloadItem[];
}) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  if (!row) return null;
  const items = series
    .map((s) => ({ ...s, value: Number(row[s.key] ?? 0) }))
    .filter((s) => s.value > 0)
    .sort((a, b) => b.value - a.value);
  const extra = note?.(row);
  return (
    <div className="glass glass-strong grid min-w-[200px] gap-1.5 rounded-xl px-3 py-2.5">
      <div className="flex items-baseline justify-between gap-4">
        <span className="type-caption text-muted-foreground">{String(row[labelKey])}{extra ? `, ${extra}` : ""}</span>
        <span className="text-[14px] font-[640] tabular-nums">{amount(Number(row[totalKey] ?? 0))}</span>
      </div>
      <ul className="grid gap-1">
        {items.map((s) => (
          <li key={s.key} className="grid grid-cols-[12px_1fr_auto] items-center gap-2 type-caption">
            <span className="h-0.5 w-3 rounded-full" style={{ background: s.color }} aria-hidden="true" />
            <span className="truncate text-muted-foreground">{s.label}</span>
            <span className="font-semibold tabular-nums text-foreground">{amount(s.value)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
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
  /** Double-click or double-tap on the chart (zoom reset). */
  onDoubleClick?: () => void;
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
  onDoubleClick,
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
        <div onDoubleClick={onDoubleClick} className="rounded-lg has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-solid has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring">
          <ChartContainer config={config} role="img" aria-label={label} className={chartClassName}>
            {children}
          </ChartContainer>
        </div>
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

const MIN_ZOOM_POINTS = 30;

/** The visible stretch of a long chart: indexes into its rows. Not zoomed means everything. */
export function useZoom(count: number) {
  const [range, setRange] = useState<[number, number] | null>(null);
  const reset = useCallback(() => setRange(null), []);
  const last = Math.max(0, count - 1);
  const start = range ? Math.min(range[0], last) : 0;
  const end = range ? Math.min(range[1], last) : last;
  return {
    start,
    end,
    enabled: count >= MIN_ZOOM_POINTS,
    zoomed: range != null && (start > 0 || end < last),
    /** A moved handle never crosses the other (at least two points stay visible). */
    setStart: (v: number) => setRange([Math.min(v, end - 1), end]),
    setEnd: (v: number) => setRange([start, Math.max(v, start + 1)]),
    reset,
  };
}

/** Zoom controls under a long chart: two labelled sliders (native, so arrow keys, Home and End work and
 *  each has a 44 px hit area on touch) and a Reset zoom button once zoomed. */
export function ZoomControls({ zoom, count, label }: { zoom: ReturnType<typeof useZoom>; count: number; label: (index: number) => string }) {
  if (!zoom.enabled) return null;
  const slider = "h-11 w-full cursor-pointer accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/25 md:h-8";
  return (
    <div className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
      <label className="type-caption flex flex-col text-muted-foreground">
        <span>Start of range: <span className="font-semibold text-foreground">{label(zoom.start)}</span></span>
        <input type="range" min={0} max={count - 1} step={1} value={zoom.start} onChange={(e) => zoom.setStart(Number(e.target.value))} aria-label="Start of range" aria-valuetext={label(zoom.start)} className={slider} />
      </label>
      <label className="type-caption flex flex-col text-muted-foreground">
        <span>End of range: <span className="font-semibold text-foreground">{label(zoom.end)}</span></span>
        <input type="range" min={0} max={count - 1} step={1} value={zoom.end} onChange={(e) => zoom.setEnd(Number(e.target.value))} aria-label="End of range" aria-valuetext={label(zoom.end)} className={slider} />
      </label>
      {zoom.zoomed && (
        <Button variant="outline" size="sm" className="min-h-11 md:min-h-8" onClick={zoom.reset}>Reset zoom</Button>
      )}
    </div>
  );
}

// Re-exports so screens import everything chart-related from one place.
export { Area, CartesianGrid, Tooltip, XAxis, YAxis };
