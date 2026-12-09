"use client";

import { Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "@/components/ui/toast";
import { useDownload } from "@/hooks/use-download";
import { formatBytes, transactionsCsvUrl } from "@/lib/export";
import type { ListQuery } from "@/lib/activity-query";

/** Exports the transactions the list shows right now (same filter) as a CSV file. The status line is
 *  read out politely; errors stay on screen as a toast, and the button can be pressed again. */
export function ExportCsvButton({ query }: { query: ListQuery }) {
  const { state, start } = useDownload();
  const busy = state.status === "busy";

  const run = async () => {
    const end = await start(transactionsCsvUrl(query), "finpilot-transactions.csv");
    if (end.status === "done") toast.add({ title: "Export saved", description: `${end.name}, ${formatBytes(end.bytes)}`, type: "success", timeout: 4000 });
    else if (end.status === "error") toast.add({ title: "Export failed", description: end.message, type: "error" });
  };

  return (
    <>
      <Button
        variant="outline"
        disabled={busy}
        aria-label="Export the shown transactions as CSV"
        onClick={() => void run()}
      >
        {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : <Download aria-hidden="true" />}
        <span className="max-md:sr-only">{busy ? `Exporting ${formatBytes(state.bytes)}` : "Export"}</span>
      </Button>
      <span role="status" className="sr-only">{busy ? "Preparing the export" : ""}</span>
    </>
  );
}
