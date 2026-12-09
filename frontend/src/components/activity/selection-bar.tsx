"use client";

import { useState } from "react";
import { Tag, Trash2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { toast } from "@/components/ui/toast";
import { CategoryChoices } from "@/components/activity/category-picker";
import { useSelection } from "@/components/activity/selection";
import { useBulkDeleteWithUndo } from "@/components/activity/use-delete-undo";
import { useBulkCategorize, useRestoreCategories } from "@/hooks/use-screen-data";
import { isTransfer } from "@/lib/activity";
import type { ActivityItem, ToneCategory } from "@/lib/types";

/** Appears while rows are selected: the count, Set category, Delete (with Undo) and Cancel. Sticks to
 *  the bottom of the list, above the tab bar on the phone. */
export function SelectionBar({ items, categories }: { items: readonly ActivityItem[]; categories: readonly ToneCategory[] }) {
  const sel = useSelection();
  const bulkCategorize = useBulkCategorize();
  const bulkDelete = useBulkDeleteWithUndo();
  const restore = useRestoreCategories();
  const [picking, setPicking] = useState(false);
  if (!sel || !sel.selecting) return null;
  const ids = [...sel.selected];
  const n = ids.length;
  // A transfer has no category to set (it can still be deleted). A split payment is left out too: a
  // category on the whole payment ends its split, and Undo could not bring the split back.
  const chosen = ids.map((id) => items.find((x) => x.id === id)).filter((t): t is ActivityItem => !!t);
  const categorizable = chosen.filter((t) => !isTransfer(t) && !t.split_count);
  const skippedSplit = chosen.filter((t) => !isTransfer(t) && !!t.split_count).length;

  const setCategory = (categoryId: string) => {
    setPicking(false);
    const name = categories.find((c) => c.id === categoryId)?.name ?? "the category";
    // What each row had before, kept here so Undo can put it back exactly (category, who set it, confidence).
    const before = categorizable.map((t) => ({
      transaction_id: t.id,
      category_id: t.category_id,
      category_source: t.category_source ?? null,
      category_confidence: t.category_confidence ?? null,
    }));
    bulkCategorize.mutate({ ids: categorizable.map((t) => t.id), categoryId }, {
      onSuccess: (r) => toast.add({
        title: `${r.updated} ${r.updated === 1 ? "payment" : "payments"} moved to ${name}`,
        description: skippedSplit > 0 ? `${skippedSplit} split ${skippedSplit === 1 ? "payment was" : "payments were"} skipped. A split keeps its own categories.` : undefined,
        type: "success",
        timeout: 8000,
        actionProps: { children: "Undo", onClick: () => restore.mutate(before) },
      }),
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
          Set category{skippedSplit > 0 ? ` (${categorizable.length})` : ""}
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
