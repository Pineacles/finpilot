"use client";

import { Area, AreaChart, ReferenceLine, XAxis, YAxis } from "recharts";
import { AreaGradient, ChartFrame, MoneyTooltip, chartTheme, chartMotion } from "@/components/fp/chart";
import { CASHFLOW_CHART_CLASS } from "./cashflow-chart-class";
import type { ChartRow } from "@/lib/cashflow-forecast";
import { amount, amountInt, dayMonth } from "@/lib/format";

export interface CashflowChartProps { rows: ChartRow[]; ticks: string[]; stroke: string; name: string }

/** The projected balance line, with a zero line when the balance would go below it. */
export default function CashflowChart({ rows, ticks, stroke, name }: CashflowChartProps) {
  const values = rows.map((r) => r.balance);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const pad = Math.max((hi - lo) * 0.12, 1);
  // A tight range so the movement is visible; zero is included only when the balance gets near or below it.
  const domain: [number, number] = [lo < 0 || lo - pad < 0 ? Math.min(0, lo - pad) : lo - pad, hi + pad];
  const last = rows[rows.length - 1];
  return (
    <ChartFrame
      config={{ balance: { label: "Projected balance", color: stroke } }}
      label={`${name}: projected balance from ${amountInt(rows[0].balance)} today to ${amountInt(last.balance)} on ${dayMonth(last.date)}, in Swiss francs`}
      columns={[
        { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
        { key: "balance", label: "Projected balance", numeric: true, format: (v) => amount(Number(v)) },
      ]}
      rows={rows}
      chartClassName={CASHFLOW_CHART_CLASS}
    >
      <AreaChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 8 }} accessibilityLayer>
        <AreaGradient id="cf-fill" color={stroke} />
        <XAxis dataKey="date" ticks={ticks} tickFormatter={(d: string) => dayMonth(d)} {...chartTheme.xAxis} />
        <YAxis hide domain={domain} />
        {domain[0] < 0 && <ReferenceLine y={0} stroke="var(--loss)" strokeDasharray="4 4" strokeOpacity={0.7} />}
        <MoneyTooltip data={rows} dataKey="balance" xKey="date" formatLabel={(d) => dayMonth(String(d))} />
        <Area dataKey="balance" stroke={stroke} fill="url(#cf-fill)" {...chartTheme.line} type="stepAfter" activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
      </AreaChart>
    </ChartFrame>
  );
}
