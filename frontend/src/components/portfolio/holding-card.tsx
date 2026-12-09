"use client";

import { useMemo, useState } from "react";
import { AreaChart, Area, ReferenceDot, ReferenceLine } from "recharts";
import { AlertTriangle, ArrowDownToLine, ChevronDown, ChevronUp, Plus } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ChangePill } from "@/components/fp/change-pill";
import { Money } from "@/components/fp/money";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState } from "@/components/fp/states";
import {
  AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, chartTheme, chartMotion,
} from "@/components/fp/chart";
import { HoldingChip } from "@/components/portfolio/holdings-list";
import { amount, amountInt, dayMonth, fullDate, pctPoints, signed, time, zurichDay } from "@/lib/format";
import { fxLine, latestTrades, niceScale, placeMarkers } from "@/lib/portfolio";
import { monthShort } from "@/lib/plan";
import { toneVar } from "@/lib/tone";
import type { HoldingDetail, HoldingRange, TradeMarker } from "@/lib/finance-types";

const RANGES = [
  { value: "1D", label: "1D" },
  { value: "1W", label: "1W" },
  { value: "1M", label: "1M" },
  { value: "1Y", label: "1Y" },
  { value: "ALL", label: "All" },
] as const;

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

function MarkerLegend({ avg }: { avg: boolean }) {
  return (
    <ul className="type-caption flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground" aria-label="Chart legend">
      <li className="flex items-center gap-1.5">
        <span className="grid size-[17px] place-items-center rounded-full bg-foreground text-card">
          <ChevronUp className="size-3" aria-hidden="true" />
        </span>
        Buy
      </li>
      <li className="flex items-center gap-1.5">
        <span className="grid size-[17px] place-items-center rounded-full border-[1.5px] border-foreground bg-card text-foreground">
          <ChevronDown className="size-3" aria-hidden="true" />
        </span>
        Sell
      </li>
      <li className="flex items-center gap-1.5">
        <span className="grid size-4 place-items-center rounded-[4px] border-[1.5px] border-foreground bg-card text-[9px] font-bold text-foreground">D</span>
        Dividend
      </li>
      {avg && (
        <li className="flex items-center gap-1.5">
          <span className="w-4 border-t-[1.5px] border-dashed border-foreground/60" aria-hidden="true" />
          Your average cost
        </li>
      )}
    </ul>
  );
}

export interface HoldingCardProps {
  detail: HoldingDetail | undefined;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  range: HoldingRange;
  onRangeChange: (r: HoldingRange) => void;
  /** Live price of this symbol, when a quote is on hand. */
  livePrice?: number;
  onTrade: (symbol: string, side: "buy" | "sell") => void;
}

export function HoldingCardSkeleton() {
  return (
    <Card aria-hidden="true">
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center gap-3">
          <Skeleton className="size-9 rounded-[11px]" />
          <Skeleton className="h-4 w-40" />
        </div>
        <Skeleton className="h-9 w-32" />
        <Skeleton className="h-[220px] w-full" />
        <Skeleton className="h-16 w-full" />
      </CardContent>
    </Card>
  );
}

/** The selected holding: price and today, its own chart in the holding colour with your buys, sells and
 *  dividends in ink and your average cost dashed, the three position figures, the latest trades. */
export function HoldingCard({ detail, loading, failed, onRetry, range, onRangeChange, livePrice, onTrade }: HoldingCardProps) {
  const [hover, setHover] = useState<{ trade: TradeMarker; x: number; y: number } | null>(null);

  const points = useMemo(() => (detail ? detail.series.points.map((p) => ({ date: p.date, close: p.close })) : []), [detail]);
  const markers = useMemo(() => (detail ? placeMarkers(points, detail.trades) : []), [detail, points]);
  const avg = detail?.avg_cost ?? null;
  const scale = useMemo(() => {
    const vals = points.map((p) => p.close);
    if (avg != null && vals.length) {
      const lo = Math.min(...vals);
      const hi = Math.max(...vals);
      if (avg >= lo * 0.7 && avg <= hi * 1.3) vals.push(avg);
    }
    return niceScale(vals);
  }, [points, avg]);

  if (loading && !detail) return <HoldingCardSkeleton />;
  if (failed && !detail) {
    return (
      <Card>
        <CardContent>
          <ErrorState title="This holding could not be loaded" message="Select it again or try once more." onRetry={onRetry} />
        </CardContent>
      </Card>
    );
  }
  if (!detail) {
    return (
      <Card>
        <CardContent>
          <p className="type-meta text-muted-foreground">Select a holding to see its chart and trades.</p>
        </CardContent>
      </Card>
    );
  }

  const color = toneVar(detail.color_index ?? -1);
  const gradientId = `hold-${detail.symbol.replace(/[^a-z0-9]/gi, "")}`;
  const price = livePrice ?? detail.last_price;
  const domain = scale.domain;
  const spanDecimals = domain[1] - domain[0] < 12;
  const unit = detail.currency;
  const fx = fxLine(detail, zurichDay(new Date()));
  const recent = latestTrades(detail.trades, 2);
  const label = `${detail.name} price, ${points.length ? `${points.length} points from ${dayMonth(isoOf(points[0].date))} to ${dayMonth(isoOf(points[points.length - 1].date))}` : "no data"}${avg != null ? `, your average cost ${amount(avg)} ${unit}` : ""}.`;

  return (
    <Card aria-live="polite" className="h-full">
      <div className="flex items-center gap-3 px-(--card-spacing)">
        <HoldingChip symbol={detail.symbol} tone={detail.color_index} />
        <div className="flex min-w-0 flex-1 flex-col">
          <h2 className="type-card-title truncate" translate="no">
            {detail.name}
          </h2>
          <span className="type-meta text-muted-foreground">
            <span className="mono">{detail.symbol}</span>, {unit}
          </span>
        </div>
        <Link href="#trades" className="type-meta font-semibold text-accent-foreground underline-offset-4 hover:underline md:hidden">
          Details
        </Link>
      </div>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <span className="type-figure-lg" aria-label={price != null ? `${amount(price)} ${unit}` : "No price"}>
            {price != null ? amount(price) : "–"}
          </span>
          {!detail.fx_unavailable && <ChangePill fraction={detail.today_change_pct / 100} suffix="today" />}
          {detail.price_stale && <span className="type-caption text-warning">Price may be out of date</span>}
        </div>

        <SegmentedControl aria-label="Price range" value={range} onValueChange={onRangeChange} options={RANGES} size="sm" className="w-full [&>*]:flex-1" />

        {points.length < 2 ? (
          <div className="flex h-[200px] items-center justify-center rounded-xl bg-muted/40 px-4 text-center">
            <p className="type-meta text-muted-foreground">{detail.series.note ?? "No price history for this range yet."}</p>
          </div>
        ) : (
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
        )}
        {detail.series.sparse && detail.series.note && points.length >= 2 && (
          <p className="type-caption text-muted-foreground">{detail.series.note}</p>
        )}
        {points.length >= 2 && <MarkerLegend avg={avg != null} />}

        <dl className="grid grid-cols-3 divide-x divide-border rounded-2xl border border-border">
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Value ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className="text-[15px] font-[640] tabular-nums">{detail.fx_unavailable ? "No rate" : amount(detail.value)}</span>
              <span className="type-caption text-muted-foreground tabular-nums">{detail.units} units</span>
              {fx && (
                <span className={`type-caption tabular-nums ${fx.lastKnown ? "text-warning" : "text-muted-foreground"}`} data-testid="fx-line">
                  {fx.lastKnown && <AlertTriangle className="mr-1 inline size-3 align-[-1px]" aria-hidden="true" />}
                  {fx.text}
                </span>
              )}
            </dd>
          </div>
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Cost ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className="text-[15px] font-[640] tabular-nums">{amount(detail.cost_basis)}</span>
              <span className="type-caption text-muted-foreground tabular-nums">{avg != null ? `avg ${amount(avg)} ${unit}` : "no average"}</span>
            </dd>
          </div>
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Profit and loss ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className={`text-[15px] font-[640] tabular-nums ${detail.pnl > 0 ? "text-gain" : detail.pnl < 0 ? "text-loss" : ""}`}>
                {detail.fx_unavailable ? "–" : signed(detail.pnl)}
              </span>
              <span className="type-caption text-muted-foreground tabular-nums">{detail.fx_unavailable ? "" : pctPoints(detail.pnl_pct)}</span>
              {!detail.fx_unavailable && detail.price_effect != null && detail.currency_effect != null && (
                <span className="type-caption text-muted-foreground tabular-nums">
                  Price effect {signed(detail.price_effect)}, currency effect {signed(detail.currency_effect)}
                </span>
              )}
            </dd>
          </div>
        </dl>

        <div className="flex flex-col gap-1">
          <h3 className="text-[13px] font-[650]">Latest trades</h3>
          {recent.length === 0 ? (
            <p className="type-meta text-muted-foreground">No trades in this holding yet.</p>
          ) : (
            <ul className="flex flex-col">
              {recent.map((t) => (
                <li key={t.id} className="flex min-h-[48px] items-center gap-3 border-t border-border/60 py-2 first:border-t-0">
                  <span className="tone-chip size-8 rounded-[10px]" aria-hidden="true">
                    {t.type === "dividend" ? <ArrowDownToLine className="size-4" /> : t.type === "buy" ? <Plus className="size-4" /> : <ChevronDown className="size-4" />}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="text-[13.5px] font-semibold">{KIND_WORD[t.type]}</span>
                    <span className="type-caption text-muted-foreground tabular-nums">
                      {fullDate(t.date)}
                      {t.type === "dividend" ? "" : `, ${t.units} × ${amount(t.price)}`}
                    </span>
                  </span>
                  <Money
                    value={t.type === "buy" ? -t.amount : t.amount}
                    size="row"
                    state={t.type === "dividend" ? "income" : "booked"}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>

        {!detail.closed && (
          <div className="flex items-center justify-between gap-2">
            <Button variant="outline" size="sm" onClick={() => onTrade(detail.symbol, "sell")}>
              Sell
            </Button>
            <Button variant="outline" size="sm" onClick={() => onTrade(detail.symbol, "buy")}>
              <Plus data-icon="inline-start" aria-hidden="true" />
              Buy more
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
