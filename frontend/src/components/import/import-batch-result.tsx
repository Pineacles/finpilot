"use client";

import Link from "next/link";
import { CheckCircle2, ListChecks } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { StatusBadge } from "@/components/fp/status-badge";
import { fullDate } from "@/lib/format";
import { batchTotals, reconciliationWord, type FileOutcome } from "@/lib/settings-logic";

const STATE_WORD: Record<FileOutcome["state"], string> = {
  imported: "Imported",
  already: "Already imported, nothing changed",
  failed: "Not imported",
};

/** What a multi-file import did, one row per file: the period, the new lines, the balance check and,
 *  for a file that was refused, the reason. A failed file never stops the others. */
export function ImportBatchResult({ outcomes, onAgain }: { outcomes: FileOutcome[]; onAgain: () => void }) {
  const t = batchTotals(outcomes);
  return (
    <Card className="mx-auto w-full max-w-xl">
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-start gap-3">
          <span className="tone-chip mt-0.5 size-[30px] shrink-0 rounded-full" aria-hidden="true"><CheckCircle2 className="size-4" /></span>
          <div className="min-w-0">
            <h2 className="type-card-title">{t.files} files processed</h2>
            <p className="type-meta text-muted-foreground">
              {t.imported} imported, {t.already} already here{t.failed ? `, ${t.failed} refused` : ""}. {t.added} new {t.added === 1 ? "line" : "lines"}.
            </p>
          </div>
        </div>
        <ul aria-label="Files" className="flex flex-col gap-2">
          {outcomes.map((o) => {
            const rec = o.state === "imported" ? reconciliationWord(o.reconciliation) : null;
            return (
              <li key={o.name} className="flex flex-col gap-1 rounded-lg border border-border px-3.5 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <p className="truncate text-[13px] font-[600]" translate="no">{o.name}</p>
                  {rec && <StatusBadge status={rec.status} label={rec.label} />}
                </div>
                <p className="type-meta text-muted-foreground">
                  {STATE_WORD[o.state]}
                  {o.period ? `, ${fullDate(o.period.start)} to ${fullDate(o.period.end)}` : ""}
                  {o.state === "imported" ? `, ${o.added} new of ${o.lines} lines` : ""}
                </p>
                {o.error && <p role="alert" className="type-meta text-loss">{o.error.replace(/\.?$/, ".")} Nothing was imported from it.</p>}
              </li>
            );
          })}
        </ul>
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="outline" onClick={onAgain}>Import more files</Button>
          {t.review > 0 ? (
            <Button nativeButton={false} render={<Link href="/review" />}>
              <ListChecks data-icon="inline-start" aria-hidden="true" />
              Review {t.review} {t.review === 1 ? "item" : "items"}
            </Button>
          ) : (
            <Button nativeButton={false} render={<Link href="/transactions" />}>Done</Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
