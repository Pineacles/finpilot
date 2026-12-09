"use client";

import { useState } from "react";
import { Tag, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { toast } from "@/components/ui/toast";
import { CategoryChoices } from "@/components/activity/category-picker";
import { useSelection } from "@/components/activity/selection";
import { useBulkDeleteWithUndo } from "@/components/activity/use-delete-undo";
import { useBulkCategorize } from "@/hooks/use-screen-data";
import { isTransfer } from "@/lib/activity";
import type { ActivityItem, ToneCategory } from "@/lib/types";

/** Appears while rows are selected: the count, Set category, Delete (with Undo) and Cancel. Sticks to
 *  the bottom of the list, above the tab bar on the phone. */
export function SelectionBar({ items, categories }: { items: readonly ActivityItem[]; categories: readonly ToneCategory[] }) {
  const sel = useSelection();
  const bulkCategorize = useBulkCategorize();
  const bulkDelete = useBulkDeleteWithUndo();
  const [picking, setPicking] = useState(false);
  if (!sel || !sel.selecting) return null;
  const ids = [...sel.selected];
  const n = ids.length;
  // A transfer is not spending, so it has no category to set; it can still be deleted.
  const categorizable = ids.filter((id) => { const t = items.find((x) => x.id === id); return t && !isTransfer(t); });

  const setCategory = (categoryId: string) => {
    setPicking(false);
    const name = categories.find((c) => c.id === categoryId)?.name ?? "the category";
    bulkCategorize.mutate({ ids: categorizable, categoryId }, {
      onSuccess: (r) => toast.add({ title: `${r.updated} ${r.updated === 1 ? "payment" : "payments"} moved to ${name}`, type: "success", timeout: 5000 }),
    });
    sel.clear();
  };
  const remove = () => {
    void bulkDelete.run(ids);
    sel.clear();
  };

  return (
    <div
      role="region"
      aria-label="Selected payments"
      className="glass sticky bottom-[calc(100px+env(safe-area-inset-bottom))] z-20 flex flex-wrap items-center gap-2 rounded-2xl px-3 py-2 md:bottom-4"
    >
      <span className="mr-auto text-[14px] font-semibold tabular-nums" aria-live="polite">{n} selected</span>
      <Popover open={picking} onOpenChange={setPicking}>
        <PopoverTrigger render={<Button variant="outline" disabled={categorizable.length === 0} />}>
          <Tag data-icon="inline-start" aria-hidden="true" />
          Set category
        </PopoverTrigger>
        <PopoverContent align="end" side="top" className="w-[min(320px,calc(100vw-32px))] gap-1 p-1.5">
          {picking && <CategoryChoices categories={categories} value={null} onChoose={setCategory} focusSearch />}
        </PopoverContent>
      </Popover>
      <Button variant="destructive" onClick={remove} disabled={bulkDelete.pending}>
        <Trash2 data-icon="inline-start" aria-hidden="true" />
        Delete
      </Button>
      <Button variant="ghost" size="icon" aria-label="Clear selection" onClick={sel.clear}><X aria-hidden="true" /></Button>
    </div>
  );
}
