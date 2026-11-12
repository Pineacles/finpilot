"use client";

import Link from "next/link";
import { CheckCircle2, ListChecks } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { StatusBadge } from "@/components/fp/status-badge";
import { fullDate } from "@/lib/format";
import { reconciliationWord, reportTotals } from "@/lib/settings-logic";
import type { ImportReport } from "@/lib/settings-api";

function Tile({ label, value, note, accent }: { label: string; value: number; note: string; accent?: boolean }) {
  return (
    <div className="rounded-xl bg-muted px-3.5 py-3">
      <p className="type-meta text-muted-foreground">{label}</p>
      <p className={accent ? "type-figure-sm text-accent-foreground" : "type-figure-sm"}>{value}</p>
      <p className="type-meta text-muted-foreground">{note}</p>
    </div>
  );
}

export interface ResultSummary {
  filename: string;
  accountName: string | null;
  report: ImportReport;
}

/** What an import did: new lines, duplicates skipped, lines that need a look, and the balance
 *  check. The review link goes to the queue where the flagged lines wait. */
export function ImportResult({ summary, remaining, onNext }: { summary: ResultSummary; remaining: number; onNext: () => void }) {
  const t = reportTotals(summary.report);
  const first = summary.report.statements[0];
  const balance = summary.report.statements.map((s) => reconciliationWord(s.reconciliation)).find((b) => b !== null) ?? null;
  const reasons = summary.report.statements.flatMap((s) => s.review_reasons);
  const period = first?.period_start && first.period_end ? `, ${fullDate(first.period_start)} to ${fullDate(first.period_end)}` : "";

  return (
    <Card className="mx-auto w-full max-w-xl">
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-start gap-3">
          <span className="tone-chip mt-0.5 size-[30px] shrink-0 rounded-full" aria-hidden="true"><CheckCircle2 className="size-4" /></span>
          <div className="min-w-0">
            <h2 className="type-card-title">Import finished</h2>
            <p className="truncate type-meta text-muted-foreground" translate="no">{summary.filename}</p>
          </div>
        </div>
        <p className="text-[13px] text-muted-foreground">
          {t.read} {t.read === 1 ? "line" : "lines"} read{summary.accountName ? ` for ${summary.accountName}` : ""}{period}.
        </p>
        <div className="grid grid-cols-3 gap-2.5">
          <Tile label="New" value={t.added + t.merged} note={t.merged ? `${t.merged} matched pending` : "Added"} />
          <Tile label="Skipped" value={t.duplicates} note="Already here" />
          <Tile label="To review" value={t.review} note={t.review ? "Need a decision" : "Nothing open"} accent={t.review > 0} />
        </div>
        {t.failed > 0 && <p role="alert" className="text-[13px] text-loss">{t.failed} {t.failed === 1 ? "line" : "lines"} could not be read and {t.failed === 1 ? "was" : "were"} left out.</p>}
        {balance && (
          <div className="flex items-center justify-between gap-3 rounded-xl border border-border px-3.5 py-3">
            <div>
              <p className="text-[13px] font-[600]">Balance check</p>
              <p className="type-meta text-muted-foreground">{balance.status === "on-track" ? "The closing balance matches the statement." : "The closing balance does not match the statement. See Review."}</p>
            </div>
            <StatusBadge status={balance.status} label={balance.label} />
          </div>
        )}
        {reasons.length > 0 && (
          <section aria-label="Needs a look" className="flex flex-col gap-1.5">
            <h3 className="text-[13px] font-[600]">Needs a look</h3>
            <ul className="flex flex-col gap-1 type-meta text-muted-foreground">
              {reasons.slice(0, 5).map((r, i) => <li key={i}>{r}</li>)}
              {reasons.length > 5 && <li>and {reasons.length - 5} more</li>}
            </ul>
          </section>
        )}
        {summary.report.statements.some((s) => s.warnings.length > 0) && (
          <Badge variant="warn" className="h-auto w-fit whitespace-normal py-1">{summary.report.statements.flatMap((s) => s.warnings)[0]}</Badge>
        )}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          {remaining > 0 ? (
            <Button variant="outline" onClick={onNext}>Import next file ({remaining} left)</Button>
          ) : (
            <Button variant="outline" nativeButton={false} render={<Link href="/transactions" />}>Done</Button>
          )}
          {t.review > 0 && (
            <Button nativeButton={false} render={<Link href="/review" />}>
              <ListChecks data-icon="inline-start" aria-hidden="true" />
              Review {t.review} {t.review === 1 ? "item" : "items"}
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
