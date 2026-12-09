"use client";

import { useEffect, useRef, useState } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/** Stand-in for a chart while its code loads. The chart area keeps its height class and the row of
 *  the "Show as table" button (44 px on touch) stays reserved, so the card does not change height
 *  when the chart arrives. Pass the same `chartClassName` the chart uses. */
export function ChartSkeleton({ chartClassName, className }: { chartClassName: string; className?: string }) {
  return (
    <div className={cn("flex flex-col gap-2", className)} role="status" aria-busy="true">
      <span className="sr-only">Loading chart</span>
      <Skeleton className={cn("w-full rounded-lg", chartClassName)} />
      <div className="flex justify-end">
        <Skeleton className="h-11 w-32 md:h-8" />
      </div>
    </div>
  );
}

/** Renders `children` once the placeholder is close to the viewport (300 px early), so a chart far
 *  below the fold does not download its code until the reader scrolls toward it. Without
 *  IntersectionObserver the children render at once. */
export function WhenNear({ children, fallback, rootMargin = "300px" }: { children: React.ReactNode; fallback: React.ReactNode; rootMargin?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (typeof IntersectionObserver === "undefined") {
      setNear(true);
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setNear(true);
          io.disconnect();
        }
      },
      { rootMargin },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [rootMargin]);
  if (near) return <>{children}</>;
  return <div ref={ref}>{fallback}</div>;
}
