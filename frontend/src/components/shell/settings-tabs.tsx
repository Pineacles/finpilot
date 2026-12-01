"use client";

import Link from "next/link";
import { motion } from "motion/react";
import { setNavTarget, useNavTarget } from "@/hooks/use-nav-target";
import { cn } from "@/lib/utils";
import { SETTINGS_NAV, isActive } from "@/lib/nav";

/** Categories and Rules live under Settings: this strip links the three routes on each of them. */
export function SettingsTabs() {
  const pathname = useNavTarget();
  if (!SETTINGS_NAV.some((i) => isActive(pathname, i))) return null;
  return (
    <nav aria-label="Settings sections" className="mb-4 flex w-fit max-w-full gap-0.5 overflow-x-auto rounded-lg bg-muted p-[3px] md:mb-5">
      {SETTINGS_NAV.map((item) => {
        const active = isActive(pathname, item);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            onClick={() => setNavTarget(item.href)}
            className={cn(
              "relative isolate flex h-9 shrink-0 items-center rounded-[9px] px-3.5 text-[13.5px] font-medium transition-colors duration-150 md:h-8",
              active ? "font-semibold text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {active && (
              <motion.span
                layoutId="settings-tab"
                aria-hidden="true"
                className="absolute inset-0 -z-10 rounded-[9px] bg-control shadow-[0_1px_2px_rgb(0_0_0/.12),inset_0_1px_0_var(--sheen)]"
                transition={{ type: "tween", duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              />
            )}
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
