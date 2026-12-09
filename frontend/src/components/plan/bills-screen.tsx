"use client";

import { useState } from "react";
import { AlertTriangle, Check, FileUp, QrCode, ReceiptText, Trash2, Undo2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { useQrBillMutation, useQrBills } from "@/hooks/use-qr-bills";
import { amount, fullDate, zurichDay } from "@/lib/format";
import { invalidBillOf, qrBillsApi } from "@/lib/qr-bills-api";
import {
  SCAN_ACCEPT, canSave, dueState, errorsOf, formatIban, formatReference, openTotals, referenceLabel,
  scanFileProblem, sortBills, warningsOf, type ParsedBill, type QrBill,
} from "@/lib/qr-bills";

type Mode = "upload" | "paste";

/** Bills: read a Swiss QR-bill from a photo, a PDF or pasted text, check it against the Swiss Payment
 *  Standards, and keep it as a bill to pay. Everything is read on this server; nothing is sent elsewhere. */
export function BillsScreen() {
  const bills = useQrBills();
  const [mode, setMode] = useState<Mode>("upload");
  const [found, setFound] = useState<ParsedBill[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [text, setText] = useState("");

  const run = async (job: () => Promise<ParsedBill[]>) => {
    setBusy(true);
    setError(null);
    setFound([]);
    try {
      setFound(await job());
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work. Try again.");
    } finally {
      setBusy(false);
    }
  };
  const onFile = (file: File | undefined) => {
    if (!file) return;
    const problem = scanFileProblem(file);
    if (problem) { setError(problem); setFound([]); return; }
    void run(async () => (await qrBillsApi.scan(file)).bills);
  };

  return (
    <div className="stagger flex flex-col gap-4">
      <Card>
        <CardHeading icon={QrCode} kind="bills" title="Add a bill" description="Read a Swiss QR-bill from a photo, a PDF or pasted text. It is checked and read on your own server and sent nowhere else." />
        <CardContent className="flex flex-col gap-4">
          <SegmentedControl<Mode> aria-label="How to add" value={mode} onValueChange={(m) => { setMode(m); setError(null); setFound([]); }} options={[{ value: "upload", label: "Photo or PDF" }, { value: "paste", label: "Paste text" }]} />
          {mode === "upload" ? (
            <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed border-border px-4 py-8 text-center transition-colors duration-120 hover:bg-muted has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring">
              {busy ? <Spinner aria-hidden="true" /> : <FileUp className="size-6 text-muted-foreground" aria-hidden="true" />}
              <span className="text-[14px]">Drop a bill here, or <span className="font-[600] text-accent-foreground underline underline-offset-2">choose a file</span></span>
              <span className="type-meta text-muted-foreground">PNG, JPEG or PDF with the payment part, up to 8 MB</span>
              <input type="file" accept={SCAN_ACCEPT} className="sr-only" disabled={busy} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; onFile(f); }} />
            </label>
          ) : (
            <div className="flex flex-col gap-2">
              <Label htmlFor="qr-text">QR code text</Label>
              <Textarea id="qr-text" value={text} onChange={(e) => setText(e.target.value)} rows={6} maxLength={4000} spellCheck={false} placeholder={"SPC\n0200\n1\nCH..."} className="max-h-48 overflow-y-auto font-mono text-[13px]" />
              <Button className="self-start" disabled={busy || text.trim() === ""} onClick={() => void run(async () => [await qrBillsApi.parse(text)])}>
                {busy ? <Spinner aria-hidden="true" /> : <Check aria-hidden="true" />}Check
              </Button>
            </div>
          )}
          {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
          {found.map((b, i) => (
            <Preview key={`${b.payload.length}-${i}`} bill={b} onSaved={() => { setFound([]); setText(""); }} />
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeading icon={ReceiptText} kind="bills" title="Bills to pay" description="Open bills with an amount and a due date count in your cash-flow projection." />
        <CardContent>
          {bills.isError && !bills.data ? <ErrorState title="Bills could not be loaded" onRetry={() => bills.refetch()} />
            : !bills.data ? <LoadingBlock><SkeletonRows count={3} /></LoadingBlock>
            : bills.data.length === 0 ? <EmptyState icon={ReceiptText} title="No bills yet" description="Add a QR-bill above to keep its payment details and due date." className="border-0 p-2" />
            : <BillList bills={sortBills(bills.data)} />}
        </CardContent>
      </Card>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col">
      <dt className="type-meta text-muted-foreground">{label}</dt>
      <dd className="break-words text-[14px] font-medium" translate="no">{children}</dd>
    </div>
  );
}

function Preview({ bill, onSaved }: { bill: ParsedBill; onSaved: () => void }) {
  const [due, setDue] = useState("");
  const [serverIssues, setServerIssues] = useState<ParsedBill | null>(null);
  const save = useQrBillMutation((v: { payload: string; due: string | null }) => qrBillsApi.create(v.payload, v.due));
  const shown = serverIssues ?? bill;
  const errors = errorsOf(shown);
  const warnings = warningsOf(shown);
  const ok = canSave(bill) && !serverIssues;

  const submit = async () => {
    try {
      const saved = await save.mutateAsync({ payload: bill.payload, due: due || null });
      toast.add({ title: `Saved the bill from ${saved.creditor_name}`, type: "success", timeout: 3500 });
      onSaved();
    } catch (e) {
      const invalid = invalidBillOf(e);
      if (invalid) setServerIssues(invalid);
      else toast.add({ title: e instanceof Error ? e.message : "The bill could not be saved.", type: "error", timeout: 5000 });
    }
  };

  return (
    <section aria-label="Bill found" className="flex flex-col gap-4 rounded-xl border border-border bg-card p-4">
      <div className="flex flex-wrap items-center gap-2">
        {errors.length === 0 ? <Badge variant="ok"><Check aria-hidden="true" />Valid QR-bill</Badge> : <Badge variant="bad"><AlertTriangle aria-hidden="true" />Not a valid QR-bill</Badge>}
        {bill.already_saved_as && <Badge variant="neutral">Already saved</Badge>}
        {bill.qr_iban && <Badge variant="neutral">QR-IBAN</Badge>}
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
        <Fact label="Pay to">{bill.creditor.name || "-"}{bill.creditor.address && <span className="block text-[13px] font-normal text-muted-foreground">{bill.creditor.address}</span>}</Fact>
        <Fact label="Amount">{bill.amount === null ? (errors.some((i) => i.field === "amount") ? "-" : "Open: you enter it") : `${bill.currency} ${amount(bill.amount)}`}</Fact>
        <Fact label="Account (IBAN)"><span className="font-mono text-[13px]">{formatIban(bill.iban) || "-"}</span></Fact>
        <Fact label={referenceLabel(bill.reference_type)}><span className="font-mono text-[13px]">{bill.reference ? formatReference(bill.reference_type, bill.reference) : "-"}</span></Fact>
        {(bill.message || bill.billing_info) && <Fact label="Message">{[bill.message, bill.billing_info].filter(Boolean).join(" ")}</Fact>}
        {bill.debtor && <Fact label="Billed to">{bill.debtor.name}</Fact>}
      </dl>
      {(errors.length > 0 || warnings.length > 0) && (
        <ul className="flex flex-col gap-1.5" aria-label="Problems found">
          {errors.map((i) => <li key={i.code + i.field} role="alert" className="flex gap-2 text-[13.5px] text-destructive"><AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{i.message}</li>)}
          {warnings.map((i) => <li key={i.code + i.field} className="flex gap-2 text-[13.5px] text-warning"><AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />{i.message}</li>)}
        </ul>
      )}
      {ok && (
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="bill-due">Due date (optional)</Label>
            <Input id="bill-due" type="date" value={due} onChange={(e) => setDue(e.target.value)} className="bg-card text-base" />
          </div>
          <Button disabled={save.isPending} onClick={() => void submit()}>{save.isPending ? <Spinner aria-hidden="true" /> : <Check aria-hidden="true" />}Save bill</Button>
        </div>
      )}
    </section>
  );
}

function BillList({ bills }: { bills: QrBill[] }) {
  const today = zurichDay(new Date());
  const update = useQrBillMutation((v: { id: string; status?: "open" | "paid"; due_date?: string }) => qrBillsApi.update(v.id, v));
  const remove = useQrBillMutation((id: string) => qrBillsApi.remove(id));
  const totals = openTotals(bills);
  return (
    <div className="flex flex-col gap-3">
      {totals.length > 0 && <p className="type-meta text-muted-foreground">Open: {totals.map((t) => `${t.currency} ${amount(t.total)}`).join(", ")}</p>}
      <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
        {bills.map((b) => {
          const state = b.status === "open" ? dueState(b.due_date, today) : "none";
          return (
            <li key={b.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:gap-4">
              <div className="flex min-w-0 flex-1 flex-col gap-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`truncate text-[14.5px] font-semibold ${b.status === "paid" ? "text-muted-foreground" : ""}`} translate="no">{b.creditor_name}</span>
                  {b.status === "paid" && <Badge variant="ok"><Check aria-hidden="true" />Paid{b.paid_on ? ` ${fullDate(b.paid_on)}` : ""}</Badge>}
                  {state === "overdue" && <Badge variant="bad">Overdue</Badge>}
                  {state === "soon" && <Badge variant="warn">Due soon</Badge>}
                </div>
                <span className="type-meta text-muted-foreground">
                  {b.due_date ? `Due ${fullDate(b.due_date)}` : "No due date"}{b.message ? `, ${b.message}` : ""}
                </span>
              </div>
              <div className="flex items-center justify-between gap-3 sm:justify-end">
                {b.amount === null ? <span className="type-meta text-muted-foreground">Open amount</span> : <Money value={b.amount} size="row" currency={false} />}
                <span className="type-meta text-muted-foreground">{b.currency}</span>
                <span className="flex shrink-0 items-center gap-1">
                  {b.status === "open"
                    ? <Button size="sm" variant="outline" disabled={update.isPending} onClick={() => update.mutate({ id: b.id, status: "paid" })} aria-label={`Mark ${b.creditor_name} paid`}><Check aria-hidden="true" />Paid</Button>
                    : <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => update.mutate({ id: b.id, status: "open" })} aria-label={`Reopen ${b.creditor_name}`}><Undo2 aria-hidden="true" />Reopen</Button>}
                  <Button size="icon" variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(b.id)} aria-label={`Delete the bill from ${b.creditor_name}`}><Trash2 aria-hidden="true" /></Button>
                </span>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
