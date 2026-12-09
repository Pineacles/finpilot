"use client";

import { Suspense, useMemo } from "react";
import Link from "next/link";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Bar, BarChart, Cell, ReferenceLine } from "recharts";
import { ArrowLeftRight, BarChart3, ChevronLeft, ListTree, Store } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { CategoryLink } from "@/components/fp/category-link";
import { CartesianGrid, ChartFrame, StackTooltipContent, Tooltip, XAxis, YAxis, chartMotion, chartTheme, steadyTooltip } from "@/components/fp/chart";
import { EmptyState } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { TransactionRow } from "@/components/activity/transaction-row";
import { SuggestBudgetLink } from "@/components/plan/suggest-budget-link";
import { DetailSheet } from "@/components/activity/detail-sheet";
import { useActivityParams } from "@/components/activity/use-activity-params";
import { useDeleteWithUndo } from "@/components/activity/use-delete-undo";
import { PageTitle } from "@/components/shell/page-actions";
import { screensApi } from "@/lib/api";
import { screenApi } from "@/lib/screen-api";
import { toneSlot } from "@/lib/tone";
import { categoryTransactionsHref } from "@/lib/category-averages";
import { groupByMonth } from "@/lib/activity";
import { amount } from "@/lib/format";
import { monthLong, monthShort } from "@/lib/plan";
import { toneVar } from "@/lib/tone";
import { useOverviewQuery } from "@/hooks/queries";
import { useToneCategoriesQuery } from "@/hooks/use-screen-data";
import type { ToneCategory } from "@/lib/types";
import { cn } from "@/lib/utils";

const PAGE = 30;
const NO_CATEGORIES: ToneCategory[] = [];

function Figure({ label, value, note, tone }: { label: string; value: React.ReactNode; note?: React.ReactNode; tone?: "loss" | "gain" }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 rounded-xl bg-muted/60 px-3.5 py-3">
      <span className="type-caption text-muted-foreground">{label}</span>
      <span className="text-[19px] font-[680] tabular-nums leading-tight">{value}</span>
      {note && <span className={cn("type-caption tabular-nums", tone === "loss" ? "font-semibold text-loss" : tone === "gain" ? "font-semibold text-gain" : "text-muted-foreground")}>{note}</span>}
    </div>
  );
}

/** Payments of the category and everything below it, asked of the server page by page (the whole
 *  history, not the app-wide latest rows), grouped by month under a header that stays in view. */
function Payments({ id, monthTotals }: { id: string; monthTotals: ReadonlyMap<string, number> }) {
  const { params, set } = useActivityParams();
  const categoriesQuery = useToneCategoriesQuery();
  const overview = useOverviewQuery();
  const remove = useDeleteWithUndo();
  const list = useInfiniteQuery({
    queryKey: ["transactions", "category", id],
    queryFn: ({ pageParam }) => screenApi.activity({ category_id: id, include_children: true, kind: "regular", limit: PAGE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, all) => (last.length === PAGE ? all.length * PAGE : undefined),
  });
  const categories = categoriesQuery.data ?? NO_CATEGORIES;
  const accountMap = useMemo(() => new Map((overview.data?.accounts ?? []).map((a) => [a.id, a.name])), [overview.data]);
  const categoryMap = useMemo(() => new Map(categories.map((c) => [c.id, c])), [categories]);
  const mine = useMemo(() => (list.data?.pages ?? []).flat().filter((t) => t.status !== "void"), [list.data]);
  const months = useMemo(() => groupByMonth(mine), [mine]);
  const loading = list.isLoading || categoriesQuery.isLoading;
  return (
    <section aria-labelledby="payments-h" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 id="payments-h" className="type-card-title">Payments</h2>
        <Button variant="outline" size="sm" nativeButton={false} render={<Link href={categoryTransactionsHref(id, true)} />}>
          <ArrowLeftRight data-icon="inline-start" aria-hidden="true" />
          See in transactions
        </Button>
      </div>
      {list.isError && <ErrorState title="Payments could not be loaded" onRetry={() => list.refetch()} />}
      {loading ? (
        <LoadingBlock><Skeleton className="h-40" /></LoadingBlock>
      ) : mine.length === 0 && !list.isError ? (
        <EmptyState icon={ArrowLeftRight} title="No payments in this category yet" />
      ) : (
        <>
          <div className="flex flex-col gap-4">
            {months.map((g, i) => {
              // The category's own figure for months it covers; a month past that shows its loaded rows
              // only when nothing more of it is still to come.
              const complete = i < months.length - 1 || !list.hasNextPage;
              const known = monthTotals.get(g.month);
              const total = known ?? (complete ? Math.abs(g.items.reduce((sum, t) => sum + t.amount, 0)) : null);
              return (
                <section key={g.month} aria-labelledby={`m-${g.month}`} className="flex flex-col gap-2">
                  <div className="sticky top-0 z-10 -mx-1 flex items-baseline justify-between bg-background/95 px-2 py-2 backdrop-blur-sm">
                    <h3 id={`m-${g.month}`} className="text-[13px] font-[650]">{monthLong(g.month)} {g.month.slice(0, 4)}</h3>
                    {total != null && <span className="type-meta tabular-nums text-muted-foreground">{amount(total)}</span>}
                  </div>
                  <ul className="surface surface-flat overflow-hidden px-3 py-0.5 md:rounded-[20px] md:px-4 [&>li+li]:border-t [&>li+li]:border-border">
                    {g.items.map((t) => (
                      <TransactionRow
                        key={t.id}
                        t={t}
                        accountName={accountMap.get(t.account_id)}
                        tone={t.category_id && categoryMap.get(t.category_id)?.color_index != null ? toneSlot(categoryMap.get(t.category_id)?.color_index as number) : null}
                        onOpen={(tx) => set({ tx, view: null, focus: null }, "push")}
                        onCategory={(tx) => set({ tx, view: null, focus: "category" }, "push")}
                        onSplit={(tx) => set({ tx, view: "split", focus: null }, "push")}
                        onDelete={(tx) => { const row = mine.find((x) => x.id === tx); if (row) void remove.run(tx, row.merchant); }}
                      />
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>
          {list.hasNextPage && (
            <Button variant="outline" className="self-center" disabled={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()}>
              {list.isFetchingNextPage ? "Loading…" : "Show more"}
            </Button>
          )}
        </>
      )}
      <DetailSheet
        id={params.tx}
        view={params.view}
        focusCategory={params.focusCategory}
        accounts={accountMap}
        categories={categories}
        onClose={() => set({ tx: null, view: null, focus: null })}
        onView={(v) => set({ view: v === "split" ? "split" : null })}
      />
    </section>
  );
}

function Inner({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["category-detail", id, 12], queryFn: () => screensApi.categoryDetail(id, 12) });
  const d = q.data;
  const monthTotals = useMemo(() => new Map((d?.months_list ?? []).map((m) => [m.month, m.total])), [d]);

  if (q.isError) {
    return (
      <div className="flex max-w-[860px] flex-col gap-4">
        <BackLink />
        <ErrorState title="This category could not be loaded" message="It may have been deleted. Check your connection and try again." onRetry={() => void q.refetch()} />
      </div>
    );
  }
  if (!d) {
    return (
      <div className="flex max-w-[860px] flex-col gap-4">
        <BackLink />
        <LoadingBlock className="flex flex-col gap-4"><Skeleton className="h-28" /><Skeleton className="h-64" /></LoadingBlock>
      </div>
    );
  }

  const color = toneVar(d.category.color_index ?? -1);
  const budget = d.budgets[0];
  const rows = d.months_list.map((m) => ({ ...m, label: monthShort(m.month), longLabel: `${monthLong(m.month)} ${m.month.slice(0, 4)}` }));
  const hasBars = rows.some((r) => r.total !== 0);
  const kindWord = d.kind === "income" ? "earned" : "spent";
  const maxMerchant = Math.max(1, ...d.top_merchants.map((m) => m.total));

  return (
    <div className="stagger content-in flex max-w-[980px] flex-col gap-4">
      <PageTitle text={d.category.name} back={{ href: "/stats", label: "Statistics" }} />
      <Card>
        <CardContent className="flex flex-col gap-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex size-11 shrink-0 items-center justify-center rounded-xl" style={{ background: `color-mix(in srgb, ${color} 16%, transparent)` }} aria-hidden="true">
                <span className="size-3.5 rounded-full" style={{ background: color }} />
              </span>
              <div className="min-w-0">
                <p className="type-meta flex flex-wrap items-center gap-x-2 text-muted-foreground">
                  <Badge variant="secondary" className="capitalize">{d.category.type}</Badge>
                  {d.category.parent_id && <span>in <CategoryLink categoryId={d.category.parent_id} className="font-medium text-foreground">{d.category.parent_name}</CategoryLink></span>}
                </p>
              </div>
            </div>
            <Button variant="outline" size="sm" nativeButton={false} render={<Link href="/averages" />}>
              <BarChart3 data-icon="inline-start" aria-hidden="true" />
              All averages
            </Button>
          </div>
          <div className="grid grid-cols-2 gap-2.5 md:grid-cols-4">
            <Figure label="This month so far" value={<Money value={d.this_month} size="body" className="text-[19px]" />} />
            <Figure label="Average a month" value={<Money value={d.monthly_average} size="body" className="text-[19px]" />} note={`Median ${amount(d.median_month)}`} />
            <Figure label="Last month" value={<Money value={d.last_month} size="body" className="text-[19px]" />} />
            {d.kind === "expense" ? (
              budget ? (
                <Figure
                  label={`Budget, ${budget.period}`}
                  value={<Money value={budget.remaining} size="body" className="text-[19px]" />}
                  note={budget.spent > budget.amount ? `${amount(budget.spent - budget.amount)} over ${amount(budget.amount)}` : `left of ${amount(budget.amount)}`}
                  tone={budget.spent > budget.amount ? "loss" : undefined}
                />
              ) : (
                <Figure label="Budget" value={<span className="text-[15px] font-semibold text-muted-foreground">No budget</span>} note={d.suggested_budget != null ? <SuggestBudgetLink categoryId={d.category.id} name={d.category.name} amount={d.suggested_budget} /> : undefined} />
              )
            ) : (
              <Figure label="Payments in 12 months" value={d.payments} />
            )}
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)] lg:items-start">
        <Card>
          <CardHeading icon={BarChart3} kind="bank" title={`${d.kind === "income" ? "Earned" : "Spent"} per month`} description={`Last 12 months, ${d.payments} payments. The running month is lighter.`} />
          <CardContent>
            {!hasBars ? <EmptyState icon={BarChart3} title={`Nothing ${kindWord} in this period`} /> : (
              <ChartFrame
                config={{ total: { label: d.category.name, color } }}
                label={`${d.category.name} ${kindWord} per month for the last 12 months, average ${amount(d.monthly_average)} a month.`}
                rows={rows}
                columns={[{ key: "longLabel", label: "Month" }, { key: "total", label: `CHF`, numeric: true, format: (v: unknown) => amount(Number(v)) }]}
                chartClassName="h-[220px] aspect-auto"
              >
                <BarChart data={rows} margin={chartTheme.margin} accessibilityLayer>
                  <CartesianGrid {...chartTheme.grid} />
                  <XAxis dataKey="label" {...chartTheme.xAxis} interval={0} />
                  <YAxis {...chartTheme.yAxis} />
                  <Tooltip cursor={chartTheme.barCursor} {...steadyTooltip} content={<StackTooltipContent series={[{ key: "total", label: d.category.name, color }]} labelKey="longLabel" note={(r) => (r.running ? "so far" : undefined)} />} />
                  {d.monthly_average > 0 && <ReferenceLine y={d.monthly_average} stroke="var(--foreground)" strokeOpacity={0.45} strokeDasharray="4 4" />}
                  <Bar dataKey="total" fill={color} radius={chartTheme.bar.radius} {...chartMotion()}>
                    {rows.map((r) => <Cell key={r.month} fillOpacity={r.running ? 0.5 : 1} />)}
                  </Bar>
                </BarChart>
              </ChartFrame>
            )}
            <p className="type-caption mt-2 flex items-center gap-1.5 text-muted-foreground"><span className="h-0 w-4 border-t border-dashed border-foreground/50" aria-hidden="true" />Average {amount(d.monthly_average)} a month</p>
          </CardContent>
        </Card>

        <div className="flex flex-col gap-4">
          <Card>
            <CardHeading icon={Store} kind="bills" title="Top receivers" description="Last 12 full months" />
            <CardContent>
              {d.top_merchants.length === 0 ? <p className="type-meta text-muted-foreground">No payments in this period.</p> : (
                <ul className="flex flex-col gap-2.5">
                  {d.top_merchants.map((m) => (
                    <li key={m.merchant} className="flex flex-col gap-1">
                      <div className="flex items-baseline justify-between gap-3">
                        <Link
                          href={`${categoryTransactionsHref(id)}&search=${encodeURIComponent(m.merchant)}`}
                          className="min-w-0 truncate rounded-sm text-[13.5px] font-medium outline-none hover:underline focus-visible:underline focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring"
                          translate="no"
                        >{m.merchant}</Link>
                        <span className="shrink-0 text-[13.5px] font-semibold tabular-nums">{amount(m.total)}</span>
                      </div>
                      <span className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true"><span className="block h-full rounded-full" style={{ width: `${(m.total / maxMerchant) * 100}%`, background: color }} /></span>
                      <span className="type-caption text-muted-foreground">{m.payments} payment{m.payments === 1 ? "" : "s"}</span>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          {d.children.length > 0 && (
            <Card>
              <CardHeading icon={ListTree} title="Sub-categories" />
              <CardContent>
                <ul className="-mx-1 flex flex-col divide-y divide-border/60">
                  {d.children.map((c) => (
                    <li key={c.category_id} className="flex items-center justify-between gap-3 px-1 py-2">
                      <span className="flex min-w-0 items-center gap-2"><span className="tone-dot" style={{ ["--tone" as string]: toneVar(c.color_index ?? -1) }} aria-hidden="true" /><CategoryLink categoryId={c.category_id} className="truncate text-[14px] font-medium">{c.name}</CategoryLink></span>
                      <span className="flex flex-col items-end leading-tight"><span className="text-[14px] font-semibold tabular-nums">{amount(c.total_in_period)}</span><span className="type-caption tabular-nums text-muted-foreground">{amount(c.monthly_average)} a month</span></span>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          )}
        </div>
      </div>

      <Payments id={id} monthTotals={monthTotals} />
    </div>
  );
}

function BackLink() {
  return (
    <Link href="/stats" className="-ml-1 flex w-fit items-center gap-1 rounded-md px-1 py-1 text-[13.5px] font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring">
      <ChevronLeft className="size-4" aria-hidden="true" />Statistics
    </Link>
  );
}

export function CategoryScreen({ id }: { id: string }) {
  return (
    <Suspense fallback={<LoadingBlock><Skeleton className="h-64" /></LoadingBlock>}>
      <Inner id={id} />
    </Suspense>
  );
}
