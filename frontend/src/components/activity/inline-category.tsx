"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ToneDot } from "@/components/fp/card-heading";
import { CategoryChoices } from "@/components/activity/category-picker";
import { useSaveTransaction, useToneCategoriesQuery } from "@/hooks/use-screen-data";
import { screenApi } from "@/lib/screen-api";
import type { ToneSlot } from "@/lib/tone";
import type { ActivityItem } from "@/lib/types";
import { cn } from "@/lib/utils";

/** More other payments than this ask "Change N payments?" before they change. */
export const CONFIRM_ABOVE = 20;

interface Pending { id: string; name: string; others: number }

function Body({ t, onDone }: { t: ActivityItem; onDone: () => void }) {
  const qc = useQueryClient();
  const cats = useToneCategoriesQuery().data ?? [];
  const save = useSaveTransaction();
  const [pending, setPending] = useState<Pending | null>(null);

  const choose = async (id: string) => {
    if (id === t.category_id) { onDone(); return; }
    const name = cats.find((c) => c.id === id)?.name ?? "this category";
    // Same rule as the sheet: other payments of the merchant are offered the category too.
    const others = await qc
      .fetchQuery({ queryKey: ["transactions", "similar", t.id], queryFn: () => screenApi.similarCount(t.id), staleTime: 60_000 })
      .then((r) => r.count)
      .catch(() => 0);
    if (others === 0) {
      save.mutate({ id: t.id, category_id: id, apply_category_to_all: false });
      onDone();
    } else setPending({ id, name, others });
  };
  const commit = (all: boolean) => {
    if (!pending) return;
    save.mutate({ id: t.id, category_id: pending.id, apply_category_to_all: all });
    onDone();
  };

  if (pending) {
    const many = pending.others > CONFIRM_ABOVE;
    return (
      <div role="group" aria-labelledby={`inline-ask-${t.id}`} className="flex flex-col gap-3 p-2.5">
        <p id={`inline-ask-${t.id}`} className="text-[13.5px] font-semibold">
          {many ? `Change ${pending.others + 1} payments?` : `Also use ${pending.name}?`}
        </p>
        <p className="type-meta text-muted-foreground">
          {many ? `This sets ${pending.name} on this payment and on ${pending.others} other ` : `Use ${pending.name} for my ${pending.others} other `}
          <span translate="no">{t.merchant}</span> {pending.others === 1 ? "payment" : "payments"}.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => commit(true)} autoFocus={!many}>Change all</Button>
          <Button size="sm" variant="outline" onClick={() => commit(false)} autoFocus={many}>Only this one</Button>
        </div>
      </div>
    );
  }
  return <CategoryChoices categories={cats} value={t.category_id} onChoose={(id) => void choose(id)} focusSearch />;
}

/** The category of a row as a chip: opens the category list as a popover in place, saves at once
 *  (optimistic, like the sheet) and asks the same apply-to-all question. Meant to sit above the row's
 *  own click target (`relative z-10`, pointer events on). */
export function InlineCategory({ t, tone, label, className }: { t: ActivityItem; tone: ToneSlot | null; label: string; className?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        aria-label={`Category of ${t.merchant}: ${label}. Change it`}
        className={cn(
          "pointer-events-auto relative z-10 -ml-1 inline-flex min-w-0 max-w-full items-center gap-1.5 rounded-md px-1 py-0.5 text-left outline-none transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-ring before:absolute before:inset-x-0 before:-inset-y-2.5 before:content-['']",
          className,
        )}
      >
        {tone ? <ToneDot tone={tone} /> : <span className="size-2 shrink-0 rounded-full border border-dashed border-muted-foreground" aria-hidden="true" />}
        <span className="truncate">{label}</span>
        <ChevronDown className="size-3 shrink-0 opacity-60" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(320px,calc(100vw-32px))] gap-1 p-1.5" onPointerDown={(e) => e.stopPropagation()}>
        {open && <Body t={t} onDone={() => setOpen(false)} />}
      </PopoverContent>
    </Popover>
  );
}
