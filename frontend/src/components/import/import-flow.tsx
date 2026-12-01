"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { FileText, FileX2, Loader2, Table2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock, useOnline } from "@/components/fp/states";
import { StatusBadge } from "@/components/fp/status-badge";
import { CsvMapperModal } from "@/components/csv-mapper-modal";
import { DropZone } from "@/components/import/drop-zone";
import { ImportResult, type ResultSummary } from "@/components/import/import-result";
import { Field, selectClass } from "@/components/settings/fields";
import { fullDate } from "@/lib/format";
import { failedOutcome, fileOutcome, fileProblem, importOrder, previewTotals, reconciliationWord, reportFailure, type FileOutcome } from "@/lib/settings-logic";
import { ImportBatchResult } from "@/components/import/import-batch-result";
import { settingsApi, type ImportReport, type StatementPreview } from "@/lib/settings-api";
import { clearSharedFiles, readSharedFiles, shareNotice } from "@/lib/share-stash";
import { invalidateMoney } from "@/hooks/use-screen-data";
import { useSettingsAccountsQuery } from "@/hooks/use-settings-data";
import type { ImportResult as LegacyResult } from "@/lib/types";

function size(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

type PreviewState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; preview: StatementPreview };

/** The import screen: choose or drop a file (or arrive from the share sheet), pick the account,
 *  see what the import would do (a dry run that stores nothing), then import and read the result. */
export function ImportFlow() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const online = useOnline();
  const accounts = useSettingsAccountsQuery();
  const [files, setFiles] = useState<File[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const [accountId, setAccountId] = useState("");
  const [state, setState] = useState<PreviewState>({ status: "idle" });
  const [importing, setImporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [result, setResult] = useState<ResultSummary | null>(null);
  const [mapping, setMapping] = useState(false);
  // "Import all": every waiting file in turn, oldest first; a refused file does not stop the others.
  const [bulk, setBulk] = useState<{ done: number; total: number } | null>(null);
  const [outcomes, setOutcomes] = useState<FileOutcome[] | null>(null);
  const [fromShare, setFromShare] = useState(false);
  // A shared file is only held here: nothing is read or sent to the server until the person says so.
  const [held, setHeld] = useState<File[]>([]);
  const [shareChecked, setShareChecked] = useState(params.get("shared") !== "1");
  const token = useRef(0);

  const file = files[0] ?? null;

  // A file shared to the installed app waits in the share stash; pick it up once and ask before using it.
  useEffect(() => {
    if (params.get("shared") !== "1") return;
    let alive = true;
    readSharedFiles()
      .then((shared) => {
        if (!alive) return;
        const ok = shared.map((s) => new File([s.blob], s.name, { type: s.type })).filter((f) => !fileProblem(f.name, f.size));
        if (ok.length) setHeld(ok);
        else if (shared.length) setProblem("The shared file is not a statement this app can read. Use CSV, PDF or camt.053 XML.");
      })
      .catch(() => alive && setProblem("The shared file could not be read. Choose it again below."))
      .finally(() => alive && setShareChecked(true));
    return () => { alive = false; };
  }, [params]);

  const addFiles = (picked: File[]) => {
    const good: File[] = [];
    let bad: string | null = null;
    for (const f of picked) {
      const p = fileProblem(f.name, f.size);
      if (p) bad = `${f.name}: ${p}`; else good.push(f);
    }
    setProblem(bad);
    if (good.length) { setFiles((prev) => [...prev, ...good]); setResult(null); }
  };

  const runPreview = useCallback(async (f: File, account: string) => {
    const mine = ++token.current;
    setState({ status: "loading" });
    setImportError(null);
    try {
      const preview = await settingsApi.previewStatement(f, account);
      if (token.current === mine) setState({ status: "ready", preview });
    } catch (err) {
      if (token.current === mine) setState({ status: "error", message: err instanceof Error ? err.message : "The file could not be checked." });
    }
  }, []);

  useEffect(() => {
    if (!file) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void runPreview(file, accountId);
  }, [file, accountId, runPreview]);

  const drop = () => {
    token.current++;
    if (fromShare && files.length <= 1) { void clearSharedFiles(); setFromShare(false); }
    setFiles((prev) => prev.slice(1));
    setState({ status: "idle" });
    setImportError(null);
  };

  const finish = async (summary: ResultSummary) => {
    setResult(summary);
    invalidateMoney(qc);
    void qc.invalidateQueries({ queryKey: ["settings", "accounts"] });
    if (fromShare) { void clearSharedFiles(); setFromShare(false); }
    setFiles((prev) => prev.slice(1));
    setState({ status: "idle" });
  };

  const accountName = (report: ImportReport) => {
    const id = accountId || report.statements[0]?.account_id;
    return accounts.data?.find((a) => a.id === id)?.name ?? null;
  };

  const doImport = async () => {
    if (!file) return;
    setImporting(true);
    setImportError(null);
    try {
      const report = await settingsApi.importStatement(file, accountId);
      const failure = reportFailure(report);
      if (failure) setImportError(failure);
      else await finish({ filename: file.name, accountName: accountName(report), report });
    } catch (err) {
      setImportError(err instanceof Error ? err.message : "The import failed.");
    } finally {
      setImporting(false);
    }
  };

  const importAll = async () => {
    const queue = importOrder(files);
    setImporting(true);
    setImportError(null);
    token.current++; // the single-file preview in flight is no longer wanted
    const results: FileOutcome[] = [];
    for (const f of queue) {
      setBulk({ done: results.length, total: queue.length });
      try {
        results.push(fileOutcome(f.name, await settingsApi.importStatement(f, accountId)));
      } catch (err) {
        results.push(failedOutcome(f.name, err instanceof Error ? err.message : "The import failed."));
      }
    }
    invalidateMoney(qc);
    void qc.invalidateQueries({ queryKey: ["settings", "accounts"] });
    if (fromShare) { void clearSharedFiles(); setFromShare(false); }
    setBulk(null);
    setImporting(false);
    setFiles([]);
    setState({ status: "idle" });
    setOutcomes(results);
  };

  const onMapped = async (legacy: LegacyResult) => {
    const f = file;
    setMapping(false);
    if (!f) return;
    const report: ImportReport = {
      duplicate_file: false, filename: f.name, connector: "generic_csv",
      statements: [{
        part_index: 0, status: "committed", batch_id: null, account_id: accountId || null, period_start: null, period_end: null,
        rows_total: legacy.total_rows, rows_inserted: legacy.imported, rows_merged: 0, rows_duplicate: legacy.skipped, rows_failed: 0,
        reconciliation: "not_applicable", reconciliation_diff: null, needs_review: legacy.uncategorized > 0,
        review_reasons: legacy.uncategorized > 0 ? [`${legacy.uncategorized} lines have no category yet`] : [], warnings: [], error: null,
      }],
    };
    await finish({ filename: f.name, accountName: accountName(report), report });
  };

  const checkShared = () => {
    setFiles(held);
    setFromShare(true);
    setHeld([]);
  };
  const discardShared = () => {
    void clearSharedFiles();
    setHeld([]);
  };

  // Cancelling or finishing a shared file must not leave it in the stash.
  const cancelAll = () => {
    if (fromShare) void clearSharedFiles();
    router.push("/transactions");
  };

  const totals = useMemo(() => (state.status === "ready" ? previewTotals(state.preview) : null), [state]);
  const preview = state.status === "ready" ? state.preview : null;
  const csvUnrecognized = preview && !preview.recognized && file?.name.toLowerCase().match(/\.(csv|tsv)$/);
  const canImport = !!preview && preview.recognized && !preview.duplicate_file && !!totals && totals.refused.length < preview.statements.length && online && !importing;

  if (outcomes) {
    return <ImportBatchResult outcomes={outcomes} onAgain={() => setOutcomes(null)} />;
  }

  if (result) {
    return <ImportResult summary={result} remaining={files.length} onNext={() => setResult(null)} />;
  }

  if (!shareChecked) {
    return <LoadingBlock delay={0}><Skeleton className="mx-auto h-56 w-full max-w-xl" /></LoadingBlock>;
  }

  return (
    <div className="mx-auto flex w-full max-w-xl flex-col gap-4">
      {!file && held.length > 0 && (
        <Card>
          <CardContent className="flex flex-col gap-3">
            <p role="status" className="text-[14px]" translate="no">{shareNotice(held[0].name, held[0].size)}</p>
            {held.length > 1 && <p className="type-meta text-muted-foreground">{held.length - 1} more shared with it.</p>}
            <p className="type-meta text-muted-foreground">Nothing is read until you check it. Only check a file you shared yourself.</p>
            <div className="flex gap-2">
              <Button onClick={checkShared}>Check it</Button>
              <Button variant="ghost" onClick={discardShared}>Discard</Button>
            </div>
          </CardContent>
        </Card>
      )}
      {!file && held.length === 0 && (
        <>
          <DropZone onFiles={addFiles} />
          {problem && <p role="alert" className="text-[13px] text-loss">{problem}</p>}
          <p className="type-meta text-muted-foreground">
            Valiant, PostFinance and Viseca exports, Viseca card bill PDFs and camt.053 files are recognised. Choose several files at once to import them in order. The same file twice does nothing, and lines already in FinPilot are skipped.
          </p>
        </>
      )}

      {file && (
        <Card>
          <CardContent className="flex flex-col gap-4">
            <div className="flex items-center gap-3">
              <span className="tone-chip size-10 shrink-0 rounded-[11px]" aria-hidden="true"><FileText className="size-5" /></span>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[14px] font-[600]" translate="no">{file.name}</p>
                <p className="type-meta text-muted-foreground">{size(file.size)}{files.length > 1 ? `, ${files.length - 1} more waiting` : ""}</p>
              </div>
              <Button variant="ghost" size="icon" onClick={drop} disabled={importing} aria-label="Remove this file"><X aria-hidden="true" /></Button>
            </div>

            <Field label="Account" hint="Detect uses the account named in the file. Choose one for a file that does not say.">
              {(p) => (
                <select {...p} className={selectClass} value={accountId} disabled={importing} onChange={(e) => setAccountId(e.target.value)}>
                  <option value="">Detect from the file</option>
                  {(accounts.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              )}
            </Field>

            {state.status === "loading" && (
              <LoadingBlock delay={150}><Skeleton className="h-28" /></LoadingBlock>
            )}
            {state.status === "error" && (
              <ErrorState title="The file could not be checked" message={`${state.message.replace(/\.?$/, ".")} Nothing was imported.`} onRetry={() => void runPreview(file, accountId)} />
            )}

            {preview && totals && (
              <section aria-label="What the import would do" className="flex flex-col gap-3">
                {preview.duplicate_file && (
                  <p role="status" className="rounded-lg bg-muted px-3.5 py-2.5 text-[13px]">This exact file was imported before. Importing it again changes nothing.</p>
                )}
                {csvUnrecognized && (
                  <div className="flex flex-col gap-2.5 rounded-lg bg-muted px-3.5 py-3">
                    <p className="text-[13px]">This CSV is not from a bank FinPilot knows. Tell it which column is the date, the amount and the text.</p>
                    <div><Button size="sm" variant="outline" onClick={() => setMapping(true)}><Table2 data-icon="inline-start" aria-hidden="true" />Map columns</Button></div>
                  </div>
                )}
                {preview.recognized && !preview.duplicate_file && (
                  <div className="grid grid-cols-3 gap-2.5">
                    {[
                      { l: "New", v: totals.add + totals.merge },
                      { l: "Skipped", v: totals.skip },
                      { l: "To review", v: totals.review },
                    ].map((x) => (
                      <div key={x.l} className="rounded-xl bg-muted px-3 py-2.5">
                        <p className="type-meta text-muted-foreground">{x.l}</p>
                        <p className="type-figure-sm">{x.v}</p>
                      </div>
                    ))}
                  </div>
                )}
                {preview.recognized && preview.statements.map((s) => {
                  const rec = reconciliationWord(s.reconciliation);
                  return (
                    <div key={s.part_index} className="flex flex-col gap-1.5 rounded-lg border border-border px-3.5 py-3">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-[13px] font-[600]">
                          {s.period_start && s.period_end ? `${fullDate(s.period_start)} to ${fullDate(s.period_end)}` : `Statement ${s.part_index + 1}`}
                          <span className="font-normal text-muted-foreground">, {s.rows_total} lines</span>
                        </p>
                        {rec && <StatusBadge status={rec.status} label={rec.label} />}
                      </div>
                      {s.would_create_account && <p className="type-meta text-muted-foreground">A new account is created for this statement.</p>}
                      {!s.ok && <p role="alert" className="flex items-center gap-1.5 type-meta text-loss"><FileX2 className="size-3.5" aria-hidden="true" />{s.error ?? "This statement would be refused."}</p>}
                      {s.warnings.map((w, i) => <p key={i} className="type-meta text-muted-foreground">{w}</p>)}
                    </div>
                  );
                })}
              </section>
            )}

            {importError && <ErrorState title="The import did not go through" message={`${importError.replace(/\.?$/, ".")} Nothing was changed.`} />}
            {!online && <p role="status" className="type-meta text-muted-foreground">You are offline. Importing needs a connection.</p>}

            <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <Button variant="outline" onClick={cancelAll} disabled={importing}>Cancel</Button>
              {files.length > 1 && (
                <Button variant="outline" onClick={() => void importAll()} disabled={importing || !online}>
                  {bulk ? `Importing ${bulk.done + 1} of ${bulk.total}…` : `Import all ${files.length} files`}
                </Button>
              )}
              <Button onClick={() => void doImport()} disabled={!canImport}>
                {importing && <Loader2 className="animate-spin" data-icon="inline-start" aria-hidden="true" />}
                {importing ? "Importing…" : totals && totals.add + totals.merge > 0 ? `Import ${totals.add + totals.merge} new ${totals.add + totals.merge === 1 ? "line" : "lines"}` : "Import"}
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {!file && !problem && state.status === "idle" && files.length === 0 && params.get("shared") === "1" && (
        <EmptyState
          icon={FileX2}
          title="No shared file found"
          description="Share a statement to FinPilot from another app, or choose it above."
          action={<Button variant="outline" nativeButton={false} render={<Link href="/transactions" />}>Back to activity</Button>}
        />
      )}

      {mapping && file && <CsvMapperModal file={file} onClose={() => setMapping(false)} onImported={(r) => void onMapped(r)} />}
    </div>
  );
}
