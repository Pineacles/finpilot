"use client";

import { useCallback } from "react";
import { toast } from "@/components/ui/toast";
import { useDeleteTransaction, useRestoreTransaction } from "@/hooks/use-screen-data";

/** Delete a transaction and offer Undo in a toast for 6 seconds (DESIGN.md section 11). Resolves
 *  to an error message, or null when it worked. */
export function useDeleteWithUndo() {
  const del = useDeleteTransaction();
  const restore = useRestoreTransaction();
  const run = useCallback(
    async (id: string, merchant: string): Promise<string | null> => {
      try {
        await del.mutateAsync(id);
      } catch (e) {
        return e instanceof Error ? e.message : "The transaction could not be deleted.";
      }
      toast.add({
        title: "Transaction deleted",
        description: merchant,
        timeout: 6000,
        actionProps: {
          children: "Undo",
          onClick: () => {
            restore.mutate(
              { id },
              {
                onSuccess: () => toast.add({ title: "Transaction restored", type: "success", timeout: 4000 }),
                onError: () => toast.add({ title: "Could not restore it", description: "Find it in Review under recently deleted.", type: "error" }),
              },
            );
          },
        },
      });
      return null;
    },
    [del, restore],
  );
  return { run, pending: del.isPending };
}
