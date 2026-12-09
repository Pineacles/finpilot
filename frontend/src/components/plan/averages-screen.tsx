"use client";

import { Fragment, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ChevronDown, Scale } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { SkeletonRows } from "@/components/fp/empty-state";
import { CardHeading } from "@/components/fp/card-heading";
import { CategoryLink } from "@/components/fp/category-link";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { SuggestBudgetLink } from "@/components/plan/suggest-budget-link";
import { PageActions } from "@/components/shell/page-actions";
import { screensApi } from "@/lib/api";
import { budgetMarker, sparkHeights } from "@/lib/category-averages";
import type { CategoryAverage, CategoryAverages } from "@/lib/finance-types";
import { amount, amountInt } from "@/lib/format";
import { monthLong } from "@/lib/plan";
import { toneVar } from "@/lib/tone";
import { cn } from "@/lib/utils";

type Months = "3" | "6" | "12";
type Kind = "expense" | "income";

/** A strip of one bar per full month, scaled to the row's own largest month. Decoration: the
 *  figures beside it say the same, and `title` names every month for a pointer. */
export function Strip({ series, labels, color, className }: { series: ReadonlyArray<number | null>; labels: string[]; color: string; className?: string }) {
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

/** Money without cents when it is a whole number: budgets and suggestions are round figures. */
const plain = (n: number) => (Number.isInteger(n) ? amountInt(n) : amount(n));

/** Phone: one line, what it is on the left and the verdict on the right. From md up the column header
 *  says "Budget a month", so the cell stacks the figure over the verdict, right aligned. */
function BudgetCell({ row }: { row: CategoryAverage }) {
  const b = row.budget;
  if (!b) {
    return (
      <span className="flex w-full items-center justify-between gap-2 md:flex-col md:items-end md:justify-center md:gap-0.5">
        <span className="type-caption text-muted-foreground">No budget</span>
        {row.suggested_budget != null && <SuggestBudgetLink categoryId={row.category_id} name={row.name} amount={row.suggested_budget} />}
      </span>
    );
  }
  const marker = budgetMarker(b.state);
  const diff = Math.abs(b.own_average - b.monthly);
  const Icon = b.state === "over" ? ArrowUp : ArrowDown;
  return (
    <span className="flex w-full items-center justify-between gap-2 leading-tight md:flex-col md:items-end md:justify-center md:gap-0.5">
      <span className="text-[13.5px] font-semibold tabular-nums"><span className="font-normal text-muted-foreground md:hidden">Budget </span>{plain(b.monthly)} a month</span>
      <span className={cn("type-caption inline-flex items-center gap-0.5 font-semibold tabular-nums", marker.tone === "loss" ? "text-loss" : marker.tone === "gain" ? "text-gain" : "text-muted-foreground")}>
        {b.state !== "on" && <Icon className="size-3" aria-hidden="true" />}
        {marker.word}{b.state !== "on" ? ` by ${plain(diff)}` : ""}
      </span>
    </span>
  );
}

// One explicit grid for the header and every row, so each cell sits in the column its header names.
// Columns from md up: category, month bars, average, budget, share (income has no budget column).
const COLS = {
  expense: "md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_170px_56px]",
  income: "md:grid-cols-[minmax(0,1.4fr)_minmax(110px,1fr)_96px_56px]",
} as const;

function Row({ row, labels, kind, child, expanded, onToggle }: { row: CategoryAverage; labels: string[]; kind: Kind; child?: boolean; expanded?: boolean; onToggle?: () => void }) {
  const color = toneVar(row.color_index ?? -1);
  const figures = child ? row.own : row.total;
  const hasKids = !child && row.children.length > 0;
  const own = row.own.monthly_average;
  const shareCol = kind === "expense" ? "md:col-start-5" : "md:col-start-4";
  return (
    <li className={cn("row-in", child && "bg-muted/40")}>
      {/* Phone: name and average on row 1, bars on row 2, budget on row 3. md and up: all on row 1. */}
      <div className={cn("grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 px-1 py-2.5 md:px-2", COLS[kind], child && "pl-5 md:pl-7")}>
        {/* The chevron is a real 44x44 box (size-11) pulled back into the row with negative margins, so the row keeps its height. */}
        <span className="col-start-1 row-start-1 flex min-w-0 flex-col md:col-start-1">
          <span className="flex min-w-0 items-center gap-2">
            {hasKids ? (
              <button
                type="button"
                onClick={onToggle}
                aria-expanded={expanded}
                aria-label={`${expanded ? "Hide" : "Show"} the ${row.children.length} sub-categories of ${row.name}`}
                className="-my-2 -ml-3 flex size-11 shrink-0 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-muted focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring"
              >
                <ChevronDown className={cn("size-4 transition-transform duration-150 motion-reduce:transition-none", !expanded && "-rotate-90")} aria-hidden="true" />
              </button>
            ) : null}
            <span className="tone-dot" style={{ ["--tone" as string]: color }} aria-hidden="true" />
            <CategoryLink categoryId={row.category_id ?? "uncategorized"} className={cn("truncate text-[14.5px]", child ? "font-medium" : "font-[620]")}>{row.name}</CategoryLink>
          </span>
          {hasKids && own !== 0 && <span className="type-caption truncate text-muted-foreground">of which directly in {row.name}: {plain(own)}</span>}
        </span>
        <span className="col-start-2 row-start-1 flex flex-col items-end leading-tight md:col-start-3">
          <span className="text-[15px] font-[680] tabular-nums">{amount(figures.monthly_average)}</span>
          <span className="type-caption text-muted-foreground md:hidden">a month</span>
        </span>
        <span className="col-span-2 col-start-1 row-start-2 md:col-span-1 md:col-start-2 md:row-start-1">
          <Strip series={figures.series} labels={labels} color={color} />
        </span>
        {kind === "expense" && (
          <span className="col-span-2 col-start-1 row-start-3 flex items-center md:col-span-1 md:col-start-4 md:row-start-1">
            <BudgetCell row={row} />
          </span>
        )}
        <span className={cn("hidden text-right text-[13px] tabular-nums text-muted-foreground md:row-start-1 md:block", shareCol)}>{child ? "" : `${amount(row.share).replace(/\.00$/, "")} %`}</span>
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
        className={cn("hidden items-center gap-x-3 px-2 pb-1 type-caption text-muted-foreground md:grid", COLS[kind])}
        aria-hidden="true"
      >
        <span className="col-start-1">Category</span>
        <span className="col-start-2">Month by month</span>
        <span className="col-start-3 text-right">Average a month</span>
        {kind === "expense" && <span className="col-start-4 text-right">Budget</span>}
        <span className={cn("text-right", kind === "expense" ? "col-start-5" : "col-start-4")}>Share</span>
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
    <div className="flex flex-col gap-4">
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
          <Refreshing active={q.isPlaceholderData} className="flex flex-col gap-3 pt-2">
          {q.isError && !data ? (
            <ErrorState title="Averages could not be loaded" message="Check your connection and try again." onRetry={() => void q.refetch()} />
          ) : !data ? (
            <LoadingBlock><SkeletonRows count={8} /></LoadingBlock>
          ) : data.categories.length === 0 ? (
            <EmptyState icon={Scale} title="No counted payments yet" description="Averages appear once there is at least one full month of data." />
          ) : (
            <>
              {data.months_counted < data.months && (
                <p className="type-caption text-muted-foreground">Data starts later than {data.months} months ago, so the average covers the {data.months_counted} month{data.months_counted === 1 ? "" : "s"} there is.</p>
              )}
              <List data={data} kind={kind} />
              <p className="type-caption mt-3 text-muted-foreground">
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
