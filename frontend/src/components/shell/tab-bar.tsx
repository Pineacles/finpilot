"use client";

import Link from "next/link";
import { usePrefetchOnIntent } from "@/hooks/prefetch";
import { motion } from "motion/react";
import { Plus } from "lucide-react";
import { cn } from "@/lib/utils";
import { TAB_NAV, isActive, type NavItem } from "@/lib/nav";
import { useReviewCount } from "@/hooks/use-review-count";
import { useAddSheet } from "@/components/shell/add-sheet";
import { setNavTarget, useNavTarget } from "@/hooks/use-nav-target";

function Tab({ item, active, badge }: { item: NavItem; active: boolean; badge?: number }) {
  const Icon = item.icon;
  const intent = usePrefetchOnIntent();
  return (
    <Link
      href={item.href}
      onClick={() => setNavTarget(item.href)}
      {...intent(item.href)}
      aria-current={active ? "page" : undefined}
      className={cn(
        "relative isolate flex h-14 min-w-14 flex-1 flex-col items-center justify-center gap-0.5 rounded-[22px] text-[11px] font-semibold transition-[color,transform] duration-150 active:scale-[.96]",
        active ? "text-accent-foreground" : "text-muted-foreground",
      )}
    >
      {active && (
        <motion.span
          layoutId="tab-active"
          aria-hidden="true"
          className="absolute inset-0 -z-10 rounded-[22px] bg-accent"
          transition={{ type: "tween", duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
        />
      )}
      <Icon className="size-[22px]" strokeWidth={active ? 2.2 : 1.8} aria-hidden="true" />
      <span>{item.label}</span>
      {badge ? (
        <span className="absolute top-1 left-1/2 ml-2.5 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-primary px-[5px] text-[10.5px] font-bold text-primary-foreground tabular-nums ring-2 ring-[var(--glass-strong)]">
          <span className="sr-only">{badge} to review</span>
          <span aria-hidden="true">{badge}</span>
        </span>
      ) : null}
    </Link>
  );
}

/** Phone navigation: floating glass tab bar, Home, Activity, centre Add, Invest, Plan. */
export function TabBar() {
  const pathname = useNavTarget();
  const review = useReviewCount();
  const { openAdd } = useAddSheet();
  const [home, activity, invest, plan] = TAB_NAV;
  return (
    <nav
      aria-label="Main"
      className="glass fixed inset-x-4 bottom-[calc(22px+env(safe-area-inset-bottom))] z-30 flex h-16 items-center gap-1 rounded-3xl px-2 md:hidden"
      style={{ borderRadius: 32 }}
    >
      <Tab item={home} active={isActive(pathname, home)} />
      <Tab item={activity} active={isActive(pathname, activity)} badge={review > 0 ? review : undefined} />
      <div className="flex h-14 w-14 shrink-0 items-center justify-center">
        <button
          type="button"
          onClick={openAdd}
          aria-label="Add or import"
          className="flex size-[52px] items-center justify-center rounded-full bg-primary text-primary-foreground shadow-[inset_0_1px_0_rgb(255_255_255/.28),0_8px_18px_-10px_var(--primary)] transition-transform duration-120 ease-out active:scale-[.97] focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring"
        >
          <Plus className="size-6" strokeWidth={2.4} aria-hidden="true" />
        </button>
      </div>
      <Tab item={invest} active={isActive(pathname, invest)} />
      <Tab item={plan} active={isActive(pathname, plan)} />
    </nav>
  );
}
