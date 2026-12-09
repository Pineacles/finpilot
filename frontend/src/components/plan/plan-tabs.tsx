"use client";

import { setNavTarget, useNavTarget } from "@/hooks/use-nav-target";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { prefetchRoute } from "@/hooks/prefetch";
import { SegmentedControl } from "@/components/fp/segmented-control";

type Seg = "/budgets" | "/goals" | "/stats" | "/averages" | "/subscriptions" | "/cashflow" | "/bills" | "/stats/merchants";
const SEGS: readonly string[] = ["/budgets", "/goals", "/stats", "/averages", "/subscriptions", "/cashflow", "/bills", "/stats/merchants"];

/** Phone only: Plan holds Budgets, Goals, Statistics, Averages, Subscriptions, Cash flow, Bills and Merchants in one segmented control. */
export function PlanTabs() {
  const pathname = useNavTarget();
  const router = useRouter();
  const qc = useQueryClient();
  const strip = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  const shown = SEGS.includes(pathname);
  // Eight tabs do not fit a phone: the row scrolls sideways (one line, 44px high, snapping to a tab) and a
  // fade on the right edge says there is more. The current tab is brought into view.
  useEffect(() => {
    const el = strip.current;
    if (!el) return;
    const check = () => setMore(el.scrollLeft + el.clientWidth < el.scrollWidth - 4);
    el.querySelector<HTMLElement>('[aria-pressed="true"]')?.scrollIntoView({ inline: "center", block: "nearest" });
    check();
    const ro = new ResizeObserver(check);
    ro.observe(el);
    el.addEventListener("scroll", check, { passive: true });
    return () => { ro.disconnect(); el.removeEventListener("scroll", check); };
  }, [shown, pathname]);
  if (!shown) return null;
  return (
    <div className="relative -mx-[18px] mb-4 md:hidden">
      <div ref={strip} className="overflow-x-auto overscroll-x-contain px-[18px] [scrollbar-width:none] snap-x snap-proximity [&::-webkit-scrollbar]:hidden">
        <SegmentedControl<Seg>
          aria-label="Plan section"
          value={pathname as Seg}
          onValueChange={(v) => { setNavTarget(v); router.push(v); }}
          options={[
            { value: "/budgets", label: "Budgets" },
            { value: "/goals", label: "Goals" },
            { value: "/stats", label: "Stats" },
            { value: "/averages", label: "Averages" },
            { value: "/subscriptions", label: "Subscriptions" },
            { value: "/cashflow", label: "Cash flow" },
            { value: "/bills", label: "Bills" },
            { value: "/stats/merchants", label: "Merchants" },
          ]}
          onIntent={(v) => prefetchRoute(qc, v)}
          className="w-max [&>*]:shrink-0 [&>*]:snap-center [&>*]:whitespace-nowrap"
        />
      </div>
      <span
        aria-hidden="true"
        className={`pointer-events-none absolute inset-y-0 right-0 w-10 bg-gradient-to-l from-background to-transparent transition-opacity duration-150 ${more ? "opacity-100" : "opacity-0"}`}
      />
    </div>
  );
}
