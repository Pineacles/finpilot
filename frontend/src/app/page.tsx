"use client";

import Link from "next/link";
import { ChevronRight, Inbox } from "lucide-react";
import { OverviewSkeleton } from "@/components/fp/page-skeletons";
import { EditLayoutBar } from "@/components/dashboard/edit-layout-bar";
import { PageMeta } from "@/components/shell/page-actions";
import { useDashboardLayout } from "@/components/dashboard/use-dashboard-layout";
import { WIDGET_BY_ID } from "@/components/dashboard/widget-registry";
import { SPAN_CLASS } from "@/lib/dashboard";
import { longDay } from "@/lib/format";
import { useReviewCount } from "@/hooks/use-review-count";

/** Phone only: one line that leads to Review, right after the month tile. */
function ReviewBanner() {
  const count = useReviewCount();
  if (count === 0) return null;
  return (
    <Link
      href="/review"
      className="press surface flex min-h-14 items-center gap-3 rounded-[18px] px-4 py-3 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:hidden"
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
  const { layout, loading } = useDashboardLayout();
  const visible = layout.filter((item) => item.visible && WIDGET_BY_ID[item.id]);

  return (
    <div className="flex flex-col gap-4 md:gap-5">
      <PageMeta><span suppressHydrationWarning>{longDay(new Date())}</span></PageMeta>
      <EditLayoutBar />

      {loading ? (
        <OverviewSkeleton />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-8 lg:grid-cols-12">
          {visible.map((item, i) => {
            const Widget = WIDGET_BY_ID[item.id].component;
            return (
              <div key={item.id} className="contents">
                <div className={`enter min-w-0 ${SPAN_CLASS[item.span ?? WIDGET_BY_ID[item.id].defaultSpan]}`} style={{ ["--i" as string]: i }}>
                  <Widget />
                </div>
                {item.id === "month-summary" && <ReviewBanner />}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
