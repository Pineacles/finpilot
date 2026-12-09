"use client";

import { AreaChart, Area } from "recharts";
import {
  AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, chartTheme, lastPointDot, chartMotion,
} from "@/components/fp/chart";
import { amount, dayMonth } from "@/lib/format";
import { monthShort } from "@/lib/plan";
import { VALUE_CHART_CLASS } from "./value-chart-class";
import { monthTicks } from "@/lib/dashboard";

export interface ValueChartProps {
  rows: { date: string; value: number }[];
  stroke: string;
  summary: string;
  currency: string;
  longRange: boolean;
  scale: { domain: [number, number]; ticks: number[] };
  onReset: () => void;
}

/** The portfolio value line. Loaded on demand. */
export default function ValueChart({ rows, stroke, summary, currency, longRange, scale, onReset }: ValueChartProps) {
  const tickDate = (d: string) => (longRange ? monthShort(d.slice(0, 7)) : dayMonth(d));
  return (
    <ChartFrame
      config={{ value: { label: "Portfolio value", color: stroke } }}
      label={summary}
      rows={rows}
      columns={[
        { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
        { key: "value", label: `Value (${currency})`, numeric: true, format: (v) => amount(Number(v)) },
      ]}
      chartClassName={VALUE_CHART_CLASS}
      onDoubleClick={onReset}
    >
      <AreaChart data={rows} margin={chartTheme.margin} accessibilityLayer>
        <AreaGradient id="pf-value" color={stroke} />
        <CartesianGrid {...chartTheme.grid} />
        <XAxis dataKey="date" {...chartTheme.xAxis} tickFormatter={tickDate} minTickGap={36} ticks={longRange ? monthTicks(rows.map((r) => r.date)) : undefined} />
        <YAxis {...chartTheme.yAxis} domain={scale.domain} ticks={scale.ticks} />
        <MoneyTooltip data={rows} dataKey="value" xKey="date" formatLabel={(d) => dayMonth(String(d))} currency={currency} />
        <Area
          dataKey="value"
          type={chartTheme.line.type}
          stroke={stroke}
          strokeWidth={chartTheme.line.strokeWidth}
          fill="url(#pf-value)"
          dot={lastPointDot(rows.length - 1, stroke)}
          activeDot={{ ...chartTheme.activeDot, fill: stroke }}
          {...chartMotion()}
        />
      </AreaChart>
    </ChartFrame>
  );
}
