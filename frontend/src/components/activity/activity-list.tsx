"use client";

import { Fragment } from "react";
import { Money } from "@/components/fp/money";
import { TransactionRow } from "@/components/activity/transaction-row";
import type { DayGroup } from "@/lib/activity";
import { parseToneSlot, toneSlot, type ToneSlot } from "@/lib/tone";
import type { ActivityItem, ToneCategory } from "@/lib/types";
import { cn } from "@/lib/utils";

export interface ActivityListProps {
  pending: DayGroup | null;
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

function Group({ group, pending, ...rest }: Omit<ActivityListProps, "pending" | "days"> & { group: DayGroup; pending?: boolean }) {
  const { accounts, categories, onOpen, onCategory, onSplit, onDelete } = rest;
  return (
    <section aria-labelledby={`g-${group.key}`} className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between px-1">
        <h2 id={`g-${group.key}`} className="text-[13px] font-[650] text-foreground">{group.label}</h2>
        <Money value={group.total} size="body" tone="muted" className="text-[13px] font-medium" />
      </div>
      <ul className={cn(pending ? "surface-pending" : "surface surface-flat md:rounded-[20px]", "overflow-hidden px-3 py-0.5 md:px-4 [&>li+li]:border-t [&>li+li]:border-border")}>
        {group.items.map((t) => (
          <Fragment key={t.id}>
            <TransactionRow
              t={t}
              accountName={accounts.get(t.account_id)}
              tone={toneOf(t, categories)}
              onOpen={onOpen}
              onCategory={onCategory}
              onSplit={onSplit}
              onDelete={onDelete}
            />
          </Fragment>
        ))}
      </ul>
    </section>
  );
}

/** The grouped list: the pending group first (dashed), then one card per day. */
export function ActivityList({ pending, days, ...rest }: ActivityListProps) {
  return (
    <div className="flex flex-col gap-5">
      {pending && <Group group={pending} pending {...rest} />}
      {days.map((d) => (
        <Group key={d.key} group={d} {...rest} />
      ))}
    </div>
  );
}
