"use client";

import { Database, Download, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { SettingsCard } from "@/components/settings/fields";
import { useDownload } from "@/hooks/use-download";
import { EXPORT_ALL_URL, formatBytes } from "@/lib/export";

/** "Download all my data": one ZIP of JSON files with everything the signed-in user owns. */
export function DataSection() {
  const { state, start } = useDownload();
  const busy = state.status === "busy";
  return (
    <SettingsCard
      id="data"
      icon={Database}
      title="Your data"
      description="Take everything with you, in files other programs can read."
    >
      <p className="type-meta text-muted-foreground">
        The download is one ZIP file. It holds your accounts, transactions, categories, rules, budgets, goals, recurring payments,
        trips, portfolio positions and trades, and your settings, each as a JSON file, plus a manifest with the date, the format
        version and how many rows each file has. Card bill stand-ins the app created itself are marked as derived. Your password,
        sign-in sessions, agent keys, recovery codes and saved passwords or API keys are never included.
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={busy} className="h-11 md:h-9" onClick={() => void start(EXPORT_ALL_URL, "finpilot-export.zip")}>
          {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" data-icon="inline-start" aria-hidden="true" /> : <Download data-icon="inline-start" aria-hidden="true" />}
          {busy ? "Preparing your data" : "Download all my data"}
        </Button>
        <p role="status" className="type-meta text-muted-foreground">
          {busy && `${formatBytes(state.bytes)} received`}
          {state.status === "done" && `Saved ${state.name} (${formatBytes(state.bytes)}).`}
        </p>
      </div>
      {state.status === "error" && (
        <p role="alert" className="type-meta text-loss">{state.message}</p>
      )}
      <p className="type-caption text-muted-foreground">The file is not encrypted. Keep it somewhere private. You can download it up to 6 times an hour.</p>
    </SettingsCard>
  );
}
