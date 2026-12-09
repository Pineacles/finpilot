"use client";

import { useId, useState } from "react";
import { ChevronDown } from "lucide-react";
import { Money } from "@/components/fp/money";
import type { DerivedGroup } from "@/lib/activity";
import { cn } from "@/lib/utils";

/** The quiet line at the end of the pending area: bookkeeping rows the system derived for a card whose
 *  purchases come from uploaded bills. Collapsed by default; expanded, one line per bill. */
export function DerivedLine({ group, onOpen }: { group: DerivedGroup; onOpen: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const panel = useId();
  return (
    <section aria-label="Derived card rows" className="flex flex-col gap-1">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panel}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-11 w-full items-center justify-between gap-3 rounded-lg px-1 text-left text-[13px] text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/40 motion-reduce:transition-none"
      >
        <span>{group.summary}</span>
        <ChevronDown aria-hidden="true" className={cn("size-4 shrink-0 transition-transform motion-reduce:transition-none", open && "rotate-180")} />
      </button>
      {group.hint && <p className="px-1 text-[12.5px] text-muted-foreground">{group.hint}</p>}
      {open && (
        <ul id={panel} className="surface-pending overflow-hidden px-3 py-0.5 md:px-4 [&>li+li]:border-t [&>li+li]:border-border">
          {group.entries.map((e) => (
            <li key={e.key}>
              <button
                type="button"
                onClick={() => onOpen(e.open)}
                className="flex min-h-11 w-full items-center justify-between gap-3 rounded-md py-2 text-left text-[13.5px] outline-none focus-visible:ring-3 focus-visible:ring-ring/40"
              >
                <span className="min-w-0">{e.text}</span>
                <Money value={e.amount} size="body" tone="muted" className="shrink-0 text-[13px] font-medium" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
