"use client";

import { useEffect, useState } from "react";
import { CalendarClock, Brain, Database, Key, KeyRound, Landmark, Lock, Mail, Palette, ShieldCheck, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

export const SETTINGS_SECTIONS: ReadonlyArray<{ id: string; label: string; icon: LucideIcon }> = [
  { id: "planning", label: "Planning", icon: CalendarClock },
  { id: "accounts", label: "Accounts", icon: Landmark },
  { id: "mail", label: "Mail reader", icon: Mail },
  { id: "categorization", label: "Categorization", icon: Brain },
  { id: "agent-keys", label: "Agent keys", icon: Key },
  { id: "security", label: "Security", icon: Lock },
  { id: "password", label: "Password", icon: KeyRound },
  { id: "devices", label: "Devices", icon: ShieldCheck },
  { id: "data", label: "Your data", icon: Database },
  { id: "appearance", label: "Appearance", icon: Palette },
];

/** Jump links to the cards of the settings page: a sticky list on desktop, a scrolling strip on the phone. */
export function SectionNav() {
  const [active, setActive] = useState<string>(SETTINGS_SECTIONS[0].id);

  useEffect(() => {
    const fromHash = window.location.hash.slice(1);
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (SETTINGS_SECTIONS.some((s) => s.id === fromHash)) setActive(fromHash);
    const seen = new Map<string, number>();
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) seen.set(e.target.id, e.isIntersecting ? e.boundingClientRect.top : Infinity);
        const top = [...seen.entries()].filter(([, v]) => v !== Infinity).sort((a, b) => a[1] - b[1])[0];
        if (top) setActive(top[0]);
      },
      { rootMargin: "-10% 0px -70% 0px" },
    );
    for (const s of SETTINGS_SECTIONS) {
      const el = document.getElementById(s.id);
      if (el) io.observe(el);
    }
    return () => io.disconnect();
  }, []);

  return (
    <nav aria-label="Settings sections" className="-mx-[18px] flex gap-1 overflow-x-auto px-[18px] pb-1 md:mx-0 md:px-0 lg:sticky lg:top-6 lg:flex-col lg:self-start lg:overflow-visible lg:pb-0">
      {SETTINGS_SECTIONS.map(({ id, label, icon: Icon }) => (
        <a
          key={id}
          href={`#${id}`}
          onClick={() => setActive(id)}
          aria-current={active === id ? "location" : undefined}
          className={cn(
            "flex h-11 shrink-0 items-center gap-2.5 rounded-lg px-3 text-[13.5px] font-medium whitespace-nowrap outline-none transition-colors duration-120 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring lg:h-10",
            active === id ? "bg-accent text-accent-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
        >
          <Icon className="size-4" aria-hidden="true" />
          {label}
        </a>
      ))}
    </nav>
  );
}
