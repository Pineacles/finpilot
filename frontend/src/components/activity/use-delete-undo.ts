"use client";

import { useCallback } from "react";
import { toast } from "@/components/ui/toast";
import { useDeleteTransaction, useRestoreTransaction } from "@/hooks/use-screen-data";

/** Delete a transaction and offer Undo in a toast for 6 seconds (DESIGN.md section 11). The row
 *  leaves the list at once (optimistic); a failure puts it back with its own toast. Resolves to an
 *  error message, or null when it worked. */
export function useDeleteWithUndo() {
  const del = useDeleteTransaction();
  const restore = useRestoreTransaction();
  const run = useCallback(
    async (id: string, merchant: string): Promise<string | null> => {
      try {
        await del.mutateAsync(id);
      } catch (e) {
        // The hook already rolled the row back and toasted; the message is for callers that show it inline.
        return e instanceof Error ? e.message : "The transaction could not be deleted.";
      }
      toast.add({
        title: "Transaction deleted",
        description: merchant,
        timeout: 6000,
        actionProps: {
          children: "Undo",
          onClick: () => {
            // Success and failure toasts come from the restore hook itself.
            restore.mutate({ id });
          },
        },
      });
      return null;
    },
    [del, restore],
  );
  return { run, pending: del.isPending };
}
