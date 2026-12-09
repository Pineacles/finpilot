"use client";

import { useState } from "react";
import { AreaChart, Area, ReferenceDot, ReferenceLine } from "recharts";
import {
  AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, chartTheme, chartMotion,
} from "@/components/fp/chart";
import { amount, amountInt, dayMonth, time } from "@/lib/format";
import { monthShort } from "@/lib/plan";
import { toneVar } from "@/lib/tone";
import type { HoldingDetail, HoldingRange, TradeMarker } from "@/lib/finance-types";
import type { Marker } from "@/lib/portfolio";

const KIND_WORD: Record<string, string> = { buy: "Buy", sell: "Sell", dividend: "Dividend" };

function isoOf(d: string): string {
  return d.length > 10 ? `${d.replace(" ", "T")}:00Z` : d;
}

function tickFor(range: HoldingRange) {
  return (d: string) => {
    if (range === "1D") return time(isoOf(d));
    if (range === "1W" || range === "1M") return dayMonth(isoOf(d));
    return monthShort(d.slice(0, 7));
  };
}

// Trade markers are ink (foreground and card), never gain or loss: buying is not a gain.
function MarkerShape({ kind, cx, cy, onEnter, onLeave }: { kind: string; cx?: number; cy?: number; onEnter: () => void; onLeave: () => void }) {
  if (cx == null || cy == null) return <g />;
  const common = { onMouseEnter: onEnter, onMouseLeave: onLeave, onFocus: onEnter, onBlur: onLeave, tabIndex: 0, style: { outline: "none" } };
  if (kind === "dividend") {
    return (
      <g {...common}>
        <rect x={cx - 8} y={cy - 8} width={16} height={16} rx={4} fill="var(--card)" stroke="var(--foreground)" strokeWidth={1.5} />
        <text x={cx} y={cy + 3.5} textAnchor="middle" fontSize={10} fontWeight={700} fill="var(--foreground)">
          D
        </text>
      </g>
    );
  }
  const buy = kind === "buy";
  return (
    <g {...common}>
      <circle cx={cx} cy={cy} r={11} fill="transparent" />
      <circle cx={cx} cy={cy} r={8.5} fill={buy ? "var(--foreground)" : "var(--card)"} stroke={buy ? "var(--card)" : "var(--foreground)"} strokeWidth={buy ? 2.5 : 1.5} />
      <path
        d={buy ? `M${cx - 3.5} ${cy + 1.5} L${cx} ${cy - 2.5} L${cx + 3.5} ${cy + 1.5}` : `M${cx - 3.5} ${cy - 1.5} L${cx} ${cy + 2.5} L${cx + 3.5} ${cy - 1.5}`}
        fill="none"
        stroke={buy ? "var(--card)" : "var(--foreground)"}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </g>
  );
}

export interface HoldingChartProps {
  detail: HoldingDetail;
  points: { date: string; close: number }[];
  markers: Marker<TradeMarker>[];
  avg: number | null;
  scale: { domain: [number, number]; ticks: number[] };
  range: HoldingRange;
}

/** The holding's price chart with trade markers and the average-cost line. Loaded on demand. */
export default function HoldingChart({ detail, points, markers, avg, scale, range }: HoldingChartProps) {
  const [hover, setHover] = useState<{ trade: TradeMarker; x: number; y: number } | null>(null);
  const color = toneVar(detail.color_index ?? -1);
  const gradientId = `hold-${detail.symbol.replace(/[^a-z0-9]/gi, "")}`;
  const domain = scale.domain;
  const spanDecimals = domain[1] - domain[0] < 12;
  const unit = detail.currency;
  const label = `${detail.name} price, ${points.length ? `${points.length} points from ${dayMonth(isoOf(points[0].date))} to ${dayMonth(isoOf(points[points.length - 1].date))}` : "no data"}${avg != null ? `, your average cost ${amount(avg)} ${unit}` : ""}.`;
  return (
  <div className="relative">
    <ChartFrame
      config={{ close: { label: detail.name, color } }}
      label={label}
      rows={points}
      columns={[
        { key: "date", label: "Date", format: (v) => (String(v).length > 10 ? `${dayMonth(isoOf(String(v)))} ${time(isoOf(String(v)))}` : dayMonth(String(v))) },
        { key: "close", label: `Price (${unit})`, numeric: true, format: (v) => amount(Number(v)) },
      ]}
      chartClassName="h-[220px] aspect-auto md:h-[250px]"
    >
      <AreaChart data={points} margin={{ ...chartTheme.margin, right: 12 }} accessibilityLayer>
        <AreaGradient id={gradientId} color={color} strong />
        <CartesianGrid {...chartTheme.grid} />
        <XAxis dataKey="date" {...chartTheme.xAxis} tickFormatter={tickFor(range)} minTickGap={32} />
        <YAxis {...chartTheme.yAxis} domain={domain} ticks={scale.ticks} tickFormatter={(v: number) => (spanDecimals ? amount(v) : amountInt(v))} width={spanDecimals ? 52 : 44} />
        <MoneyTooltip data={points} dataKey="close" xKey="date" currency={unit} formatLabel={(d) => (String(d).length > 10 ? `${dayMonth(isoOf(String(d)))} ${time(isoOf(String(d)))}` : dayMonth(String(d)))} />
        {avg != null && avg >= domain[0] && avg <= domain[1] && (
          <ReferenceLine
            y={avg}
            stroke="var(--foreground)"
            strokeOpacity={0.55}
            strokeDasharray="5 4"
            strokeWidth={1.25}
            ifOverflow="hidden"
            label={{ value: `Your average ${amount(avg)}`, position: "insideTopLeft", dy: -4, fill: "var(--foreground)", fontSize: 11, fontWeight: 560, stroke: "var(--card)", strokeWidth: 4, strokeLinejoin: "round", paintOrder: "stroke" }}
          />
        )}
        <Area
          dataKey="close"
          type={chartTheme.line.type}
          stroke={color}
          strokeWidth={chartTheme.line.strokeWidth}
          fill={`url(#${gradientId})`}
          dot={false}
          activeDot={chartTheme.activeDot}
          {...chartMotion()}
        />
        {markers.map((m) => {
          const y = points.find((p) => p.date === m.at)?.close;
          if (y == null) return null;
          return (
            <ReferenceDot
              key={m.trade.id}
              x={m.at}
              y={y}
              ifOverflow="visible"
              r={0}
              shape={(p: { cx?: number; cy?: number }) => (
                <MarkerShape
                  kind={m.trade.type}
                  cx={p.cx}
                  cy={p.cy}
                  onEnter={() => p.cx != null && p.cy != null && setHover({ trade: m.trade, x: p.cx, y: p.cy })}
                  onLeave={() => setHover(null)}
                />
              )}
            />
          );
        })}
      </AreaChart>
    </ChartFrame>
    {hover && (
      <div
        role="status"
        className="glass glass-strong pointer-events-none absolute z-10 grid gap-0.5 rounded-lg px-2.5 py-2 type-caption"
        style={{ left: Math.min(Math.max(hover.x - 70, 0), 9999), top: Math.max(hover.y - 74, 0) }}
      >
        <span className="font-semibold text-foreground">{KIND_WORD[hover.trade.type] ?? hover.trade.type}, {dayMonth(hover.trade.date)}</span>
        <span className="tabular-nums text-muted-foreground">
          {hover.trade.type === "dividend" ? `${amount(hover.trade.amount)} ${detail.base_currency}` : `${hover.trade.units} × ${amount(hover.trade.price)} = ${amount(hover.trade.amount)} ${hover.trade.currency}`}
        </span>
      </div>
    )}
  </div>
  );
}
