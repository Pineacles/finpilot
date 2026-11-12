"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { cn } from "@/lib/utils";
import { SETTINGS_NAV, isActive } from "@/lib/nav";

/** Categories and Rules live under Settings: this strip links the three routes on each of them. */
export function SettingsTabs() {
  const pathname = usePathname();
  if (!SETTINGS_NAV.some((i) => isActive(pathname, i))) return null;
  return (
    <nav aria-label="Settings sections" className="mb-5 flex w-fit gap-0.5 rounded-lg bg-muted p-[3px]">
      {SETTINGS_NAV.map((item) => {
        const active = isActive(pathname, item);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex h-9 items-center rounded-[9px] px-3.5 text-[13.5px] font-medium transition-colors duration-120 md:h-8",
              active ? "bg-card text-accent-foreground shadow-sm" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
