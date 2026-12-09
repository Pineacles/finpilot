"use client";

import { useEffect, useMemo, useRef, useSyncExternalStore } from "react";
import Link from "next/link";
import { ChevronRight, Inbox } from "lucide-react";
import { OnboardingGuide } from "@/components/dashboard/onboarding-guide";
import { EditLayoutBar } from "@/components/dashboard/edit-layout-bar";
import { PageMeta } from "@/components/shell/page-actions";
import { useDashboardLayout } from "@/components/dashboard/use-dashboard-layout";
import { WIDGET_BY_ID } from "@/components/dashboard/widget-registry";
import { SPAN_CLASS } from "@/lib/dashboard";
import { longDay } from "@/lib/format";
import { useReviewCountState } from "@/hooks/use-review-count";
import { readReviewCountCache, writeReviewCountCache } from "@/lib/review";
import { bucketFor, heightKey, heldHeight, parseHeights, readHeightsRaw, writeHeights } from "@/lib/widget-heights";

const noopSubscribe = () => () => {};

/** Phone only: one line that leads to Review, right after the month tile. */
function ReviewBanner() {
  const { count, loading } = useReviewCountState();
  const cached = useSyncExternalStore(noopSubscribe, readReviewCountCache, () => 0);
  useEffect(() => { if (!loading) writeReviewCountCache(count); }, [loading, count]);
  // While the count is on its way the banner holds the height it had last time, so the cards below
  // do not jump down when it arrives.
  if (loading && cached > 0) return <div className="min-h-[62px] md:hidden" aria-hidden="true" />;
  if (count === 0) return null;
  return (
    <Link
      href="/review"
      className="press surface flex min-h-[62px] items-center gap-3 rounded-[18px] px-4 py-3 outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring md:hidden"
    >
      <Inbox className="size-5 text-muted-foreground" aria-hidden="true" />
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="text-[14px] font-semibold">{count} {count === 1 ? "item" : "items"} to review</span>
        <span className="type-meta text-muted-foreground">Usually takes about a minute</span>
      </span>
      <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
    </Link>
  );
}

export default function OverviewPage() {
  const { layout } = useDashboardLayout();
  // The saved layout is read from this browser right after hydration; the grid stays invisible until
  // then so the default layout is never painted first and swapped (a visible jump).
  const ready = useSyncExternalStore(noopSubscribe, () => true, () => false);
  const visible = layout.filter((item) => item.visible && WIDGET_BY_ID[item.id]);

  // Each widget holds the height it had last time while its data loads. Read right after hydration,
  // in the same render that reveals the grid, so nothing visible moves when the data arrives.
  const rawHeights = useSyncExternalStore(noopSubscribe, readHeightsRaw, () => null);
  const heights = useMemo(() => parseHeights(rawHeights), [rawHeights]);
  const bucket = useSyncExternalStore(noopSubscribe, () => bucketFor(window.innerWidth), () => "desktop" as const);
  const gridRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const grid = gridRef.current;
    if (!ready || !grid) return;
    let timer: number | undefined;
    const measure = () => {
      if (grid.querySelector('[aria-busy="true"]')) { timer = window.setTimeout(measure, 800); return; }
      // Natural heights: clear the held minimums for one synchronous read, then put them back.
      const cells = [...grid.querySelectorAll<HTMLElement>("[data-widget]")];
      const held = cells.map((c) => c.style.minHeight);
      for (const c of cells) c.style.minHeight = "0px";
      const next: Record<string, number> = {};
      for (const c of cells) next[heightKey(c.dataset.widget as string, Number(c.dataset.span), bucket)] = c.offsetHeight;
      cells.forEach((c, i) => { c.style.minHeight = held[i]; });
      writeHeights(next);
    };
    const ro = new ResizeObserver(() => { window.clearTimeout(timer); timer = window.setTimeout(measure, 1200); });
    ro.observe(grid);
    timer = window.setTimeout(measure, 1200);
    return () => { ro.disconnect(); window.clearTimeout(timer); };
  }, [ready, bucket, visible.length]);

  return (
    <div className="flex flex-col gap-4 md:gap-5">
      <PageMeta><span suppressHydrationWarning>{longDay(new Date())}</span></PageMeta>
      <OnboardingGuide />
      <EditLayoutBar />

      <div ref={gridRef} className="grid grid-cols-1 gap-4 md:grid-cols-8 lg:grid-cols-12" style={ready ? undefined : { visibility: "hidden" }}>
        {visible.map((item, i) => {
          const Widget = WIDGET_BY_ID[item.id].component;
          const span = item.span ?? WIDGET_BY_ID[item.id].defaultSpan;
          const held = ready ? heldHeight(heights, item.id, span, bucket) : undefined;
          return (
            <div key={item.id} className="contents">
              <div data-widget={item.id} data-span={span} className={`enter min-w-0 ${SPAN_CLASS[span]}`} style={{ ["--i" as string]: i, minHeight: held }}>
                <Widget />
              </div>
              {item.id === "month-summary" && <ReviewBanner />}
            </div>
          );
        })}
      </div>
    </div>
  );
}
