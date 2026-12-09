"use client";

import { Fragment, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ChevronDown, Scale } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { CategoryLink } from "@/components/fp/category-link";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { PageActions } from "@/components/shell/page-actions";
import { screensApi } from "@/lib/api";
import { budgetMarker, sparkHeights } from "@/lib/category-averages";
import type { CategoryAverage, CategoryAverages } from "@/lib/finance-types";
import { amount } from "@/lib/format";
import { monthLong } from "@/lib/plan";
import { toneVar } from "@/lib/tone";
import { cn } from "@/lib/utils";

type Months = "3" | "6" | "12";
type Kind = "expense" | "income";

/** A strip of one bar per full month, scaled to the row's own largest month. Decoration: the
 *  figures beside it say the same, and `title` names every month for a pointer. */
function Strip({ series, labels, color, className }: { series: ReadonlyArray<number | null>; labels: string[]; color: string; className?: string }) {
  const heights = sparkHeights(series);
  return (
    <span className={cn("flex h-7 items-end gap-[3px]", className)} aria-hidden="true">
      {heights.map((h, i) => (
        <span
          key={labels[i] ?? i}
          title={`${monthLong(labels[i] ?? "")}: ${series[i] == null ? "no data yet" : amount(series[i] as number)}`}
          className="flex h-full min-w-[5px] flex-1 items-end"
        >
          <span
            className="block w-full rounded-[2px] transition-[height] duration-200 ease-out motion-reduce:transition-none"
            style={{ height: h == null ? 2 : `${Math.max(h * 100, h > 0 ? 6 : 2)}%`, background: h == null ? "var(--border)" : color, opacity: h == null ? 1 : 0.9 }}
          />
        </span>
      ))}
    </span>
  );
}

function BudgetCell({ row }: { row: CategoryAverage }) {
  const b = row.budget;
  if (!b) {
    return row.suggested_budget != null ? (
      <span className="type-caption text-muted-foreground">Suggested {amount(row.suggested_budget)}</span>
    ) : (
      <span className="type-caption text-muted-foreground">No budget</span>
    );
  }
  const marker = budgetMarker(b.state);
  const diff = Math.abs(b.own_average - b.monthly);
  const Icon = b.state === "over" ? ArrowUp : ArrowDown;
  return (
    <span className="flex flex-col items-end leading-tight">
      <span className="text-[13.5px] font-semibold tabular-nums">{amount(b.monthly)}</span>
      <span className={cn("type-caption inline-flex items-center gap-0.5 font-semibold tabular-nums", marker.tone === "loss" ? "text-loss" : marker.tone === "gain" ? "text-gain" : "text-muted-foreground")}>
        {b.state !== "on" && <Icon className="size-3" aria-hidden="true" />}
        {marker.word}{b.state !== "on" ? ` by ${amount(diff)}` : ""}
      </span>
    </span>
  );
}

function Row({ row, labels, kind, child, expanded, onToggle }: { row: CategoryAverage; labels: string[]; kind: Kind; child?: boolean; expanded?: boolean; onToggle?: () => void }) {
  const color = toneVar(row.color_index ?? -1);
  const figures = child ? row.own : row.total;
  const hasKids = !child && row.children.length > 0;
  return (
    <li className={cn("row-in", child && "bg-muted/40")}>
      <div className={cn("grid items-center gap-x-3 gap-y-1.5 px-1 py-2.5 md:px-2", kind === "expense" ? "grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_110px_56px]" : "grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_56px]", child && "pl-5 md:pl-7")}>
        <span className="flex min-w-0 items-center gap-2">
          {hasKids ? (
            <button
              type="button"
              onClick={onToggle}
              aria-expanded={expanded}
              aria-label={`${expanded ? "Hide" : "Show"} the ${row.children.length} sub-categories of ${row.name}`}
              className="-ml-1 flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring"
            >
              <ChevronDown className={cn("size-4 transition-transform duration-150 motion-reduce:transition-none", !expanded && "-rotate-90")} aria-hidden="true" />
            </button>
          ) : null}
          <span className="tone-dot" style={{ ["--tone" as string]: color }} aria-hidden="true" />
          <CategoryLink categoryId={row.category_id} className={cn("truncate text-[14.5px]", child ? "font-medium" : "font-[620]")}>{row.name}</CategoryLink>
          {hasKids && <span className="type-caption shrink-0 text-muted-foreground">own {amount(row.own.monthly_average)}</span>}
        </span>
        <span className="flex flex-col items-end leading-tight md:order-3">
          <span className="text-[15px] font-[680] tabular-nums">{amount(figures.monthly_average)}</span>
          <span className="type-caption text-muted-foreground md:hidden">a month</span>
        </span>
        <span className="col-span-2 row-start-2 md:order-2 md:col-span-1 md:row-start-1">
          <Strip series={figures.series} labels={labels} color={color} />
        </span>
        {kind === "expense" && (
          <span className="col-span-2 row-start-3 flex items-center justify-between gap-2 md:order-4 md:col-span-1 md:row-start-1 md:justify-end">
            <span className="type-caption text-muted-foreground md:hidden">Budget</span>
            <BudgetCell row={row} />
          </span>
        )}
        <span className="hidden text-right text-[13px] tabular-nums text-muted-foreground md:order-5 md:block">{child ? "" : `${amount(row.share).replace(/\.00$/, "")} %`}</span>
      </div>
    </li>
  );
}

function List({ data, kind }: { data: CategoryAverages; kind: Kind }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const t = data.total;
  return (
    <>
      <div
        className={cn("hidden items-center gap-x-3 px-2 pb-1 type-caption text-muted-foreground md:grid", kind === "expense" ? "md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_110px_56px]" : "md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_56px]")}
        aria-hidden="true"
      >
        <span>Category</span>
        <span>Month by month</span>
        <span className="text-right">Average a month</span>
        {kind === "expense" && <span className="text-right">Budget a month</span>}
        <span className="text-right">Share</span>
      </div>
      <ul className="flex flex-col divide-y divide-border/60" aria-label={`${kind === "expense" ? "Spending" : "Income"} per category, average a month`}>
        {data.categories.map((r) => {
          const id = r.category_id ?? "uncategorized";
          return (
            <Fragment key={id}>
              <Row row={r} labels={data.month_labels} kind={kind} expanded={!!open[id]} onToggle={() => setOpen((o) => ({ ...o, [id]: !o[id] }))} />
              {open[id] && r.children.map((c) => <Row key={c.category_id ?? c.name} row={c} labels={data.month_labels} kind={kind} child />)}
            </Fragment>
          );
        })}
      </ul>
      <div className="mt-1 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 border-t border-border px-1 pt-3 md:px-2" role="group" aria-label="Totals">
        <span className="text-[14px] font-[650]">Total</span>
        <span className="flex flex-col items-end leading-tight">
          <span className="text-[16px] font-[700] tabular-nums">{amount(t.monthly_average)}</span>
          <span className="type-caption tabular-nums text-muted-foreground">a month, {t.payments} payments</span>
        </span>
        <Strip series={t.series} labels={data.month_labels} color="var(--primary)" className="col-span-2 mt-2 h-8" />
      </div>
    </>
  );
}

export function AveragesScreen() {
  const [months, setMonths] = useState<Months>("6");
  const [kind, setKind] = useState<Kind>("expense");
  const q = useQuery({
    queryKey: ["category-averages", Number(months), kind],
    queryFn: () => screensApi.categoryAverages(Number(months), kind),
    placeholderData: keepPreviousData,
  });
  const data = q.data;
  return (
    <div className="flex max-w-[980px] flex-col gap-4">
      <PageActions>
        <SegmentedControl<Months> aria-label="Period" value={months} onValueChange={setMonths} options={[{ value: "3", label: "3M" }, { value: "6", label: "6M" }, { value: "12", label: "12M" }]} />
      </PageActions>
      <Card>
        <CardHeading
          icon={Scale}
          kind="budget"
          title={kind === "expense" ? "What you spend on average" : "What you earn on average"}
          description={data ? `${data.months_counted} full month${data.months_counted === 1 ? "" : "s"} (${monthLong(data.window_start)} to ${monthLong(data.window_end)}), without the running month` : undefined}
          action={
            <SegmentedControl<Kind> size="sm" aria-label="Spending or income" value={kind} onValueChange={setKind} options={[{ value: "expense", label: "Spending" }, { value: "income", label: "Income" }]} />
          }
        />
        <CardContent className="flex flex-col gap-3">
          <Refreshing active={q.isPlaceholderData} className="flex flex-col gap-3">
          {q.isError && !data ? (
            <ErrorState title="Averages could not be loaded" message="Check your connection and try again." onRetry={() => void q.refetch()} />
          ) : !data ? (
            <LoadingBlock><Skeleton className="h-64" /></LoadingBlock>
          ) : data.categories.length === 0 ? (
            <EmptyState icon={Scale} title="No counted payments yet" description="Averages appear once there is at least one full month of data." />
          ) : (
            <>
              {data.months_counted < data.months && (
                <p className="type-caption text-muted-foreground">Data starts later than {data.months} months ago, so the average covers the {data.months_counted} month{data.months_counted === 1 ? "" : "s"} there is.</p>
              )}
              <List data={data} kind={kind} />
              <p className="type-caption text-muted-foreground">
                A budget counts a category&apos;s own payments, so over or under compares it with the own average. Transfers, card bills and trips are left out, refunds reduce spending.
              </p>
            </>
          )}
          </Refreshing>
        </CardContent>
      </Card>
    </div>
  );
}
