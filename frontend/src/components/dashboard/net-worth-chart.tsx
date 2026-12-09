"use client";

import { Area, AreaChart, XAxis, YAxis } from "recharts";
import { AreaGradient, ChartFrame, MoneyTooltip, chartTheme, lastPointDot, chartMotion } from "@/components/fp/chart";
import { NET_WORTH_CHART_CLASS } from "./net-worth-chart-class";
import { balanceDomain, balanceLineType } from "@/lib/dashboard";
import { amount, amountInt, dayMonth } from "@/lib/format";

const monthShort = new Intl.DateTimeFormat("en-CH", { month: "short", timeZone: "Europe/Zurich" });

export interface NetWorthChartProps {
  rows: { date: string; value: number }[];
  ticks: string[];
  domain: ReturnType<typeof balanceDomain>;
  stroke: string;
  resolution: Parameters<typeof balanceLineType>[0];
  endValue: number;
}

/** The net worth line. Loaded on demand: it is the only reason the chart library is on Overview. */
export default function NetWorthChart({ rows, ticks, domain, stroke, resolution, endValue }: NetWorthChartProps) {
  return (
    <ChartFrame
      config={{ value: { label: "Net worth", color: stroke } }}
      label={`Net worth over the selected range, from ${amountInt(rows[0].value)} to ${amountInt(endValue)} Swiss francs`}
      columns={[
        { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
        { key: "value", label: "Net worth", numeric: true, format: (v) => amount(Number(v)) },
      ]}
      rows={rows}
      chartClassName={NET_WORTH_CHART_CLASS}
    >
      <AreaChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 8 }} accessibilityLayer>
        <AreaGradient id="nw-fill" color={stroke} />
        <XAxis dataKey="date" ticks={ticks} tickFormatter={(d: string) => monthShort.format(new Date(`${d}T12:00:00Z`))} {...chartTheme.xAxis} />
        <YAxis hide domain={domain} />
        <MoneyTooltip data={rows} dataKey="value" xKey="date" formatLabel={(d) => dayMonth(String(d))} />
        <Area dataKey="value" stroke={stroke} fill="url(#nw-fill)" {...chartTheme.line} type={balanceLineType(resolution)} dot={lastPointDot(rows.length - 1, stroke)} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
      </AreaChart>
    </ChartFrame>
  );
}
