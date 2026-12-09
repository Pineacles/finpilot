"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { ArrowLeftRight, FilePlus2, SearchX } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Refreshing } from "@/components/fp/refreshing";
import { ActivitySkeleton } from "@/components/fp/page-skeletons";
import { ExportCsvButton } from "@/components/fp/export-csv-button";
import { PageActions } from "@/components/shell/page-actions";
import { ActivityList } from "@/components/activity/activity-list";
import { SelectionProvider } from "@/components/activity/selection";
import { SelectionBar } from "@/components/activity/selection-bar";
import { DetailSheet } from "@/components/activity/detail-sheet";
import { FilterBar } from "@/components/activity/filter-bar";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { MonthCard, ReviewCard } from "@/components/activity/month-card";
import { useActivityParams } from "@/components/activity/use-activity-params";
import { useDeleteWithUndo } from "@/components/activity/use-delete-undo";
import { AddTransactionDialog } from "@/components/transactions/add-transaction-dialog";
import { groupActivity } from "@/lib/activity";
import { isFiltered, listQuery } from "@/lib/activity-query";
import { activityShortcut, pickRow } from "@/lib/activity-keys";
import { useOverviewQuery } from "@/hooks/queries";
import { useReviewCount } from "@/hooks/use-review-count";
import { invalidateMoney, useActivityList, useListFacets, useToneCategoriesQuery } from "@/hooks/use-screen-data";
import type { ToneCategory } from "@/lib/types";

const MAX_HIGHLIGHT_PAGES = 30;
const NO_MONTHS: string[] = [];
const NO_CATEGORIES: ToneCategory[] = [];

function ActivityInner() {
  const qc = useQueryClient();
  const { params, set } = useActivityParams();
  const categoriesQuery = useToneCategoriesQuery();
  const overview = useOverviewQuery();
  const reviewCount = useReviewCount();
  const remove = useDeleteWithUndo();

  const categories = categoriesQuery.data ?? NO_CATEGORIES;
  const accountList = useMemo(() => (overview.data?.accounts ?? []).map((a) => ({ id: a.id, name: a.name })), [overview.data]);
  const accountMap = useMemo(() => new Map(accountList.map((a) => [a.id, a.name])), [accountList]);
  const categoryMap = useMemo(() => new Map(categories.map((c) => [c.id, c])), [categories]);

  // Search is typed locally; after a 250 ms pause it drives the request straight away (not through the
  // URL round trip) and is then written to the URL. Typing stays instant and the list shows it is catching up.
  const [searchText, setSearchText] = useState(params.search);
  const [searchApplied, setSearchApplied] = useState(params.search);
  const written = useRef(new Set<string>()); // values this page put in the URL itself
  useEffect(() => {
    if (searchText === searchApplied) return;
    const t = setTimeout(() => {
      written.current.add(searchText);
      setSearchApplied(searchText);
      set({ search: searchText });
    }, 250);
    return () => clearTimeout(t);
  }, [searchText, searchApplied, set]);
  // The URL changed from outside (Clear filters, a link): follow it.
  useEffect(() => {
    if (written.current.delete(params.search)) return; // our own write coming back
    setSearchText(params.search);
    setSearchApplied(params.search);
  }, [params.search]);

  // Every control is a request parameter: the server filters, searches and pages.
  const filter = useMemo(
    () => ({
      chip: params.chip, search: searchApplied, accountId: params.accountId, month: params.month, categoryId: params.categoryId,
      includeChildren: params.includeChildren, merchant: params.merchant, fromMonth: params.fromMonth, toMonth: params.toMonth, spendingOnly: params.spendingOnly,
    }),
    [params.chip, searchApplied, params.accountId, params.month, params.categoryId, params.includeChildren, params.merchant, params.fromMonth, params.toMonth, params.spendingOnly],
  );
  const query = useMemo(() => listQuery(filter), [filter]);
  const { main, pending: pendingList, rows: items } = useActivityList(query);
  const facets = useListFacets(params.month);
  const grouped = useMemo(() => groupActivity(items, new Date(), params.chip !== "transfers"), [items, params.chip]);
  // The ids in the order they are shown (for shift-click ranges).
  const order = useMemo(() => [...(grouped.pending?.items ?? []), ...grouped.days.flatMap((g) => g.items)].map((t) => t.id), [grouped]);
  const counts = useMemo(
    () => ({ pending: facets.data?.pending ?? 0, review: facets.data?.review ?? 0, transfers: facets.data?.transfers ?? 0, uncategorized: facets.data?.uncategorized ?? 0 }),
    [facets.data],
  );
  const months = facets.data?.months ?? NO_MONTHS;
  const cardMonth = facets.data?.month ?? null;
  const totals = useMemo(
    () => (facets.data?.month ? { spent: facets.data.spent, pending: facets.data.pending_spent, income: facets.data.income, transfers: facets.data.transfers_volume } : null),
    [facets.data],
  );

  // Scrolling near the end loads the next page.
  const sentinel = useRef<HTMLDivElement | null>(null);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = main;
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !hasNextPage) return;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && !isFetchingNextPage) void fetchNextPage();
    }, { rootMargin: "800px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, items.length]);

  // A highlighted row (?highlight=ID) is looked for page by page until it is loaded.
  const highlightAt = params.highlight ? items.findIndex((t) => t.id === params.highlight) : -1;
  const loadedPages = main.data?.pages.length ?? 0;
  useEffect(() => {
    if (params.highlight && highlightAt < 0 && hasNextPage && !isFetchingNextPage && loadedPages < MAX_HIGHLIGHT_PAGES) void fetchNextPage();
  }, [params.highlight, highlightAt, hasNextPage, isFetchingNextPage, fetchNextPage, loadedPages]);

  // ?highlight=ID (from Statistics) scrolls to the row and pulses it once.
  useEffect(() => {
    if (!params.highlight || highlightAt < 0) return;
    const el = document.querySelector<HTMLElement>(`[data-tx="${CSS.escape(params.highlight)}"]`);
    el?.scrollIntoView({ block: "center" });
    el?.classList.add("animate-highlight-pulse");
  }, [params.highlight, highlightAt]);

  const refresh = () => invalidateMoney(qc);
  const open = (id: string) => set({ tx: id, view: null, focus: null }, "push");
  const openCategory = (id: string) => set({ tx: id, view: null, focus: "category" }, "push");
  // Keyboard: J and K move between rows, C changes the focused row's category, / searches.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      const action = activityShortcut({
        key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey,
        typing: !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)),
        overlayOpen: !!params.tx || !!document.querySelector("[role=dialog], [role=alertdialog]"),
      });
      if (!action) return;
      const rows = [...document.querySelectorAll<HTMLElement>("button[data-tx]")];
      const at = rows.findIndex((r) => r === document.activeElement);
      if (action === "search") {
        e.preventDefault();
        document.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
      } else if (action === "select") {
        // X ticks the focused row's checkbox (the row's own control, so the selection stays in one place).
        const box = at >= 0 ? rows[at].parentElement?.querySelector<HTMLElement>('[role="checkbox"]') : null;
        if (box) { e.preventDefault(); box.click(); }
      } else if (action === "category") {
        const id = at >= 0 ? rows[at].dataset.tx : undefined;
        if (id) { e.preventDefault(); openCategory(id); }
      } else {
        e.preventDefault();
        // The page scrolls in the window; the header is fixed or sticky. A focused row that has been
        // scrolled out of view is not "current": the move starts at the first row on screen.
        let header = 0;
        for (const h of document.querySelectorAll("header")) {
          const pos = getComputedStyle(h).position;
          const r = h.getBoundingClientRect();
          if ((pos === "fixed" || pos === "sticky") && r.top <= 1) header = Math.max(header, r.bottom);
        }
        const target = pickRow(rows.map((r) => r.getBoundingClientRect()), at, action, header, window.innerHeight);
        const next = rows[target];
        if (next) next.style.scrollMarginTop = `${header + 8}px`;
        next?.focus({ preventScroll: true });
        next?.scrollIntoView({ block: "nearest" });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const openSplit = (id: string) => set({ tx: id, view: "split", focus: null }, "push");
  const close = () => set({ tx: null, view: null, focus: null });
  const onDelete = (id: string) => {
    const t = items.find((x) => x.id === id);
    if (t) void remove.run(id, t.merchant);
  };

  const loading = main.isLoading || categoriesQuery.isLoading;
  const filtersOn = isFiltered(filter);
  const switching = searchText !== searchApplied || main.isPlaceholderData || (pendingList.isPlaceholderData && !query.status);

  return (
    <SelectionProvider order={order}>
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-6">
      <div className="flex min-w-0 flex-col gap-5">
        <PageActions>
          <ExportCsvButton query={query} />
          <Button variant="outline" nativeButton={false} render={<Link href="/import" />} aria-label="Import statement">
            <FilePlus2 aria-hidden="true" />
            <span className="max-md:sr-only">Import statement</span>
          </Button>
        </PageActions>
        <AddTransactionDialog accounts={overview.data?.accounts ?? []} categories={categories} onCreated={refresh} />

        <FilterBar
          search={searchText}
          onSearch={setSearchText}
          chip={params.chip}
          onChip={(c) => set({ chip: c })}
          counts={counts}
          accountId={params.accountId}
          accounts={accountList}
          onAccount={(a) => set({ account: a })}
          month={params.month}
          months={months}
          onMonth={(m) => set({ month: m })}
          category={params.categoryId ? `${categoryMap.get(params.categoryId)?.name ?? "One category"}${params.includeChildren ? " and below" : ""}` : null}
          onClearCategory={() => set({ category: null, children: null })}
          scope={params.merchant ? `${params.merchant}${params.fromMonth && params.toMonth ? `, ${params.fromMonth} to ${params.toMonth}` : ""}${params.spendingOnly ? ", spending" : ""}` : null}
          onClearScope={() => set({ merchant: null, from: null, to: null, spending: null })}
        />

        {main.isError && (
          <ErrorState
            title="Activity could not be loaded"
            message={items.length ? "Showing what was loaded before." : "Check your connection and try again."}
            onRetry={() => main.refetch()}
          />
        )}

        {loading ? (
          <LoadingBlock className="min-h-[360px]">
            <Skeleton className="mb-3 h-4 w-40" />
            <SkeletonRows count={6} />
          </LoadingBlock>
        ) : items.length === 0 && !main.isError ? (
          !filtersOn ? (
            <EmptyState
              icon={ArrowLeftRight}
              title="Nothing here yet. Import a statement to see your activity."
              action={<Button nativeButton={false} render={<Link href="/import" />}><FilePlus2 aria-hidden="true" />Import a statement</Button>}
              secondaryAction={<Button variant="ghost" nativeButton={false} render={<Link href="/transactions?add=1" />}>Add by hand</Button>}
            />
          ) : (
            <EmptyState
              icon={SearchX}
              title="Nothing matches these filters."
              action={filtersOn ? <Button variant="outline" onClick={() => { setSearchText(""); set({ chip: null, search: null, account: null, month: null, category: null, children: null, merchant: null, from: null, to: null, spending: null }); }}>Clear filters</Button> : undefined}
            />
          )
        ) : (
          <Refreshing active={switching} className="flex flex-col gap-5">
            {cardMonth && <CardGapNote month={cardMonth} className="lg:hidden" />}
            <ActivityList
              pending={grouped.pending}
              derived={grouped.derived}
              days={grouped.days}
              accounts={accountMap}
              categories={categoryMap}
              onOpen={open}
              onCategory={openCategory}
              onSplit={openSplit}
              onDelete={onDelete}
            />
            {hasNextPage && (
              <div ref={sentinel} className="flex min-h-12 items-center justify-center">
                <Button variant="outline" disabled={isFetchingNextPage} onClick={() => void fetchNextPage()}>
                  {isFetchingNextPage ? "Loading more" : "Show more"}
                </Button>
              </div>
            )}
            <SelectionBar items={items} categories={categories} />
          </Refreshing>
        )}
      </div>

      <aside className="hidden min-w-0 flex-col gap-4 lg:flex" aria-label="Month and review">
        {totals && cardMonth && <MonthCard month={cardMonth} totals={totals} />}
        <ReviewCard count={reviewCount} />
      </aside>

      <DetailSheet
        id={params.tx}
        view={params.view}
        focusCategory={params.focusCategory}
        accounts={accountMap}
        categories={categories}
        onClose={close}
        onView={(v) => set({ view: v === "split" ? "split" : null })}
      />
    </div>
    </SelectionProvider>
  );
}

export default function TransactionsPage() {
  return (
    <Suspense fallback={<ActivitySkeleton />}>
      <ActivityInner />
    </Suspense>
  );
}
