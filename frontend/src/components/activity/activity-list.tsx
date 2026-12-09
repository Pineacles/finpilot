"use client";

import { AnimatePresence, useReducedMotion } from "motion/react";
import { Money } from "@/components/fp/money";
import { TransactionRow } from "@/components/activity/transaction-row";
import { DerivedLine } from "@/components/activity/derived-line";
import type { DayGroup, DerivedGroup } from "@/lib/activity";
import { parseToneSlot, toneSlot, type ToneSlot } from "@/lib/tone";
import type { ActivityItem, ToneCategory } from "@/lib/types";
import { cn } from "@/lib/utils";

export interface ActivityListProps {
  pending: DayGroup | null;
  derived?: DerivedGroup | null;
  days: DayGroup[];
  accounts: ReadonlyMap<string, string>;
  categories: ReadonlyMap<string, ToneCategory>;
  onOpen: (id: string) => void;
  onCategory: (id: string) => void;
  onSplit: (id: string) => void;
  onDelete: (id: string) => void;
}

function toneOf(t: ActivityItem, categories: ReadonlyMap<string, ToneCategory>): ToneSlot | null {
  if (!t.category_id) return null;
  const c = categories.get(t.category_id);
  if (!c || c.color_index == null) return parseToneSlot(null);
  return toneSlot(c.color_index);
}

/** Rows from the top of the list that get layout animations; the rest are plain so a list of
 *  hundreds never measures hundreds of rows on every change. */
export const ANIMATED_ROWS = 40;

function Group({ group, pending, firstIndex, ...rest }: Omit<ActivityListProps, "pending" | "days" | "derived"> & { group: DayGroup; pending?: boolean; firstIndex: number }) {
  const { accounts, categories, onOpen, onCategory, onSplit, onDelete } = rest;
  const reduced = useReducedMotion();
  return (
    <section aria-labelledby={`g-${group.key}`} className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between px-1">
        <h2 id={`g-${group.key}`} className="text-[13px] font-[650] text-foreground">{group.label}</h2>
        <Money value={group.total} size="body" tone="muted" className="text-[13px] font-medium" />
      </div>
      <ul className={cn(pending ? "surface-pending" : "surface surface-flat md:rounded-[20px]", "overflow-hidden px-3 py-0.5 md:px-4 [&>li+li]:border-t [&>li+li]:border-border")}>
        <AnimatePresence initial={false}>
          {group.items.map((t, i) => (
            <TransactionRow
              key={t.id}
              t={t}
              animated={!reduced && firstIndex + i < ANIMATED_ROWS}
              accountName={accounts.get(t.account_id)}
              tone={toneOf(t, categories)}
              onOpen={onOpen}
              onCategory={onCategory}
              onSplit={onSplit}
              onDelete={onDelete}
            />
          ))}
        </AnimatePresence>
      </ul>
    </section>
  );
}

/** The grouped list: the pending group first (dashed), then one card per day, then the quiet line of derived card rows. */
export function ActivityList({ pending, derived, days, ...rest }: ActivityListProps) {
  const groups = [...(pending ? [pending] : []), ...days];
  const starts = groups.map((_, i) => groups.slice(0, i).reduce((n, g) => n + g.items.length, 0));
  return (
    <div className="flex flex-col gap-5">
      {groups.map((g, i) => (
        <Group key={g.key} group={g} pending={g === pending} firstIndex={starts[i]} {...rest} />
      ))}
      {derived && <DerivedLine group={derived} onOpen={rest.onOpen} />}
    </div>
  );
}
