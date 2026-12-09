"use client";

import { Bar, BarChart, Cell, ReferenceLine } from "recharts";
import { CartesianGrid, ChartFrame, StackTooltipContent, Tooltip, XAxis, YAxis, chartMotion, chartTheme, steadyTooltip } from "@/components/fp/chart";
import { amount } from "@/lib/format";
import { CATEGORY_CHART_CLASS } from "./category-chart-class";

export interface CategoryChartProps {
  rows: { month: string; label: string; longLabel: string; total: number; running?: boolean }[];
  name: string;
  color: string;
  kindWord: string;
  average: number;
}

/** Spending (or income) per month of one category. Loaded on demand. */
export default function CategoryChart({ rows, name, color, kindWord, average }: CategoryChartProps) {
  return (
        <ChartFrame
          config={{ total: { label: name, color } }}
          label={`${name} ${kindWord} per month for the last 12 months, average ${amount(average)} a month.`}
          rows={rows}
          columns={[{ key: "longLabel", label: "Month" }, { key: "total", label: `CHF`, numeric: true, format: (v: unknown) => amount(Number(v)) }]}
          chartClassName={CATEGORY_CHART_CLASS}
        >
          <BarChart data={rows} margin={chartTheme.margin} accessibilityLayer>
            <CartesianGrid {...chartTheme.grid} />
            <XAxis dataKey="label" {...chartTheme.xAxis} interval={0} />
            <YAxis {...chartTheme.yAxis} />
            <Tooltip cursor={chartTheme.barCursor} {...steadyTooltip} content={<StackTooltipContent series={[{ key: "total", label: name, color }]} labelKey="longLabel" note={(r) => (r.running ? "so far" : undefined)} />} />
            {average > 0 && <ReferenceLine y={average} stroke="var(--foreground)" strokeOpacity={0.45} strokeDasharray="4 4" />}
            <Bar dataKey="total" fill={color} radius={chartTheme.bar.radius} {...chartMotion()}>
              {rows.map((r) => <Cell key={r.month} fillOpacity={r.running ? 0.5 : 1} />)}
            </Bar>
          </BarChart>
        </ChartFrame>
  );
}
