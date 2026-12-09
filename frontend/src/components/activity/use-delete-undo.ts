"use client";

import { useCallback } from "react";
import { toast } from "@/components/ui/toast";
import { useBulkDeleteTransactions } from "@/hooks/queries";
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

/** Delete many transactions with one request and offer one Undo for all of them. The rows leave the
 *  list at once; a failure puts them back. Resolves to true when it worked. */
export function useBulkDeleteWithUndo() {
  const del = useBulkDeleteTransactions();
  const restore = useRestoreTransaction();
  const run = useCallback(
    async (ids: string[]): Promise<boolean> => {
      try {
        await del.mutateAsync(ids);
      } catch {
        return false; // the hook already put the rows back and said so
      }
      toast.add({
        title: ids.length === 1 ? "Transaction deleted" : `${ids.length} transactions deleted`,
        timeout: 8000,
        actionProps: { children: "Undo", onClick: () => { for (const id of ids) restore.mutate({ id }); } },
      });
      return true;
    },
    [del, restore],
  );
  return { run, pending: del.isPending };
}
