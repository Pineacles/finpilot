"use client";

import { useState } from "react";
import { CircleAlert, Clock, FileText, Link2, Mail, PenLine, Repeat, Split, Tag, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Drawer, DrawerContent, DrawerDescription, DrawerHeader, DrawerTitle } from "@/components/ui/drawer";
import { Label } from "@/components/ui/label";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";
import { Money } from "@/components/fp/money";
import { StatusBadge } from "@/components/fp/status-badge";
import { ErrorState } from "@/components/fp/states";
import { CategoryPicker } from "@/components/activity/category-picker";
import { SplitBody } from "@/components/activity/split-body";
import { BankSection } from "@/components/activity/bank-section";
import { rowState, initial, isTransfer } from "@/lib/activity";
import { amount, fullDate } from "@/lib/format";
import { categoryRuleNote, provenanceSteps, type StepIcon } from "@/lib/provenance";
import { useIsMobile } from "@/hooks/use-mobile";
import { useDeleteWithUndo } from "@/components/activity/use-delete-undo";
import { useSaveTransaction, useSimilarCount, useTransactionDetail } from "@/hooks/use-screen-data";
import { cn } from "@/lib/utils";
import type { ToneCategory, TransactionDetail } from "@/lib/types";

/** More other payments than this ask for a confirm step before they change. */
const CONFIRM_ABOVE = 20;

const STEP_ICON: Record<StepIcon, React.ComponentType<{ className?: string }>> = {
  mail: Mail, clock: Clock, file: FileText, pen: PenLine, tag: Tag, repeat: Repeat, link: Link2, alert: CircleAlert,
};

export interface DetailSheetProps {
  id: string | null;
  view: "detail" | "split";
  focusCategory: boolean;
  accounts: ReadonlyMap<string, string>;
  categories: readonly ToneCategory[];
  onClose: () => void;
  onView: (view: "detail" | "split") => void;
}

/** Transaction detail: a bottom sheet on the phone, a side sheet on desktop. Back closes it (the
 *  open row lives in the URL as ?tx=). */
export function DetailSheet(p: DetailSheetProps) {
  const isMobile = useIsMobile();
  const open = p.id !== null;
  const onOpenChange = (o: boolean) => { if (!o) p.onClose(); };
  const body = p.id ? <DetailContent key={p.id} {...p} id={p.id} /> : null;
  if (isMobile) {
    return (
      <Drawer open={open} onOpenChange={onOpenChange} showSwipeHandle>
        <DrawerContent>
          <DrawerHeader className="sr-only">
            <DrawerTitle>Transaction</DrawerTitle>
            <DrawerDescription>Category, note and where it came from.</DrawerDescription>
          </DrawerHeader>
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-[calc(16px+env(safe-area-inset-bottom))]">{body}</div>
        </DrawerContent>
      </Drawer>
    );
  }
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full gap-0 sm:max-w-[440px]">
        <SheetHeader className="sr-only">
          <SheetTitle>Transaction</SheetTitle>
          <SheetDescription>Category, note and where it came from.</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-6 pt-6 pb-6">{body}</div>
      </SheetContent>
    </Sheet>
  );
}

function DetailContent({ id, view, focusCategory, accounts, categories, onClose, onView }: DetailSheetProps & { id: string }) {
  const q = useTransactionDetail(id);
  if (q.isError) {
    return <ErrorState title="This transaction could not be loaded" message="It may have been deleted. Close this and try again." onRetry={() => q.refetch()} />;
  }
  if (!q.data) {
    return (
      <div role="status" aria-busy="true" className="flex flex-col gap-4 pt-2">
        <span className="sr-only">Loading…</span>
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-12 w-1/2" />
        <Skeleton className="h-11 w-full" />
        <Skeleton className="h-24 w-full" />
      </div>
    );
  }
  const d = q.data;
  return view === "split" ? (
    <SplitBody d={d} categories={categories} onBack={() => onView("detail")} />
  ) : (
    <DetailBody d={d} accountName={accounts.get(d.account_id)} categories={categories} focusCategory={focusCategory} onClose={onClose} onSplit={() => onView("split")} />
  );
}

function DetailBody({ d, accountName, categories, focusCategory, onClose, onSplit }: {
  d: TransactionDetail; accountName?: string; categories: readonly ToneCategory[]; focusCategory: boolean; onClose: () => void; onSplit: () => void;
}) {
  const state = rowState(d);
  const transfer = isTransfer(d);
  const save = useSaveTransaction();
  const remove = useDeleteWithUndo();
  const [categoryId, setCategoryId] = useState<string | null>(d.category_id);
  const [notes, setNotes] = useState(d.notes ?? "");
  const [applyAll, setApplyAll] = useState(true);
  const [confirming, setConfirming] = useState(false);

  const categoryChanged = categoryId !== d.category_id && categoryId !== null;
  const notesChanged = notes !== (d.notes ?? "");
  const dirty = categoryChanged || notesChanged;
  const currentName = categoryId ? categories.find((c) => c.id === categoryId)?.name ?? d.category_name : null;
  const similar = useSimilarCount(d.id, categoryChanged && !transfer);
  const others = similar.data?.count ?? 0;
  const willChangeOthers = categoryChanged && applyAll && others > 0;
  const rule = categoryChanged ? null : categoryRuleNote(d.provenance.category_source, d.merchant, d.category_name);
  const steps = provenanceSteps(d);

  // Optimistic: the row changes and the sheet closes at once. A failed save puts the row back and
  // says so in a toast (use-screen-data), so there is nothing left to show in the sheet.
  const commit = (all: boolean) => {
    save.mutate({
      id: d.id,
      ...(categoryChanged ? { category_id: categoryId as string, apply_category_to_all: all && others > 0 } : {}),
      ...(notesChanged ? { notes } : {}),
    });
    onClose();
  };
  // Changing a lot of other payments at once asks one more question before it happens.
  const onSave = () => {
    if (willChangeOthers && others > CONFIRM_ABOVE) setConfirming(true);
    else commit(applyAll);
  };

  const onDelete = () => {
    void remove.run(d.id, d.merchant);
    onClose();
  };

  return (
    <div className="flex flex-col gap-5 pt-2">
      <header className="flex items-center gap-3 pr-10">
        <span
          className={cn("tone-chip size-11 shrink-0 text-[15px] font-semibold text-foreground", state === "pending" && "border-[1.5px] border-dashed border-pending/60 bg-transparent shadow-none")}
          aria-hidden="true"
        >
          {transfer ? <Repeat className="size-5 text-muted-foreground" /> : initial(d.merchant)}
        </span>
        <div className="min-w-0">
          <h2 className="truncate text-[17px] font-[650] leading-tight" translate="no">{d.merchant}</h2>
          <p className="type-meta text-muted-foreground">{[accountName, fullDate(d.date)].filter(Boolean).join(", ")}</p>
        </div>
      </header>

      <div className="flex flex-wrap items-center gap-3">
        <Money value={d.amount} size="lg" currency={false} state={state} />
        {state === "pending" && <StatusBadge status="pending" />}
        {transfer && state !== "pending" && <StatusBadge status="transfer" />}
      </div>

      {!transfer && (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="tx-category">Category</Label>
          <CategoryPicker id="tx-category" categories={categories} value={categoryId} onChange={setCategoryId} defaultOpen={focusCategory} />
          {rule && <p className="type-meta text-muted-foreground">{rule}</p>}
          {categoryChanged && others > 0 && (
            <div className="flex items-center gap-2 pt-1">
              <Checkbox id="apply-all" checked={applyAll} onCheckedChange={(v) => setApplyAll(v === true)} />
              <Label htmlFor="apply-all" className="type-meta font-medium">
                Also use {currentName} for my {others} other <span translate="no">{d.merchant}</span> {others === 1 ? "payment" : "payments"}
              </Label>
            </div>
          )}
        </div>
      )}

      <div className="flex flex-col gap-1.5">
        <Label htmlFor="tx-note">Note</Label>
        <Textarea id="tx-note" value={notes} onChange={(e) => setNotes(e.target.value)} maxLength={1000} rows={3} placeholder="Add a note, for example who you shared it with…" className="min-h-20 bg-card text-base" />
      </div>

      {!transfer && (d.splits?.length ?? 0) > 0 && (
        <section aria-labelledby="split-h" className="flex flex-col gap-1.5">
          <h3 id="split-h" className="text-[13px] font-[650]">Split into {d.splits?.length} parts</h3>
          <ul className="flex flex-col divide-y divide-border/60 rounded-lg border border-border bg-card">
            {d.splits?.map((s) => (
              <li key={s.id} className="flex items-baseline gap-2 px-3 py-2 text-[13.5px]">
                <span className="min-w-0 flex-1 truncate">{s.category_name ?? "No category"}{s.note ? <span className="text-muted-foreground">, {s.note}</span> : null}</span>
                <span className="font-semibold tabular-nums">{amount(s.amount)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {!transfer && (
        <Button variant="outline" onClick={onSplit} className="w-full">
          <Split aria-hidden="true" />
          {(d.splits?.length ?? 0) > 0 ? "Edit split" : "Split"}
        </Button>
      )}

      <BankSection d={d} />

      <section aria-labelledby="provenance-h" className="flex flex-col gap-2.5">
        <h3 id="provenance-h" className="text-[13px] font-[650]">Where this came from</h3>
        <ul className="flex flex-col gap-3">
          {steps.map((s, i) => {
            const Icon = STEP_ICON[s.icon];
            return (
              <li key={i} className="flex gap-3">
                <span className="tone-chip mt-0.5 size-8 shrink-0 rounded-[9px]" aria-hidden="true"><Icon className="size-4" /></span>
                <span className="flex min-w-0 flex-col">
                  <span className="text-[13px] font-semibold">{s.title}</span>
                  <span className="type-meta text-muted-foreground">{s.text}</span>
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      {confirming && (
        <div role="alertdialog" aria-labelledby="confirm-bulk-h" className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4">
          <h3 id="confirm-bulk-h" className="text-[14px] font-[650]">Change {others + 1} payments?</h3>
          <p className="type-meta text-muted-foreground">
            This sets {currentName} on this payment and on {others} other <span translate="no">{d.merchant}</span> payments, and files future ones there too.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => commit(true)} autoFocus>Change all</Button>
            <Button variant="outline" onClick={() => commit(false)}>Only this one</Button>
          </div>
        </div>
      )}

      <footer className="sticky -bottom-6 flex items-center justify-between gap-2 bg-gradient-to-t from-[var(--glass-strong)] from-70% to-transparent pt-3 pb-1 max-md:-bottom-4">
        <Button variant="destructive" onClick={onDelete} disabled={remove.pending}>
          <Trash2 aria-hidden="true" />
          Delete
        </Button>
        <div className="flex items-center gap-2">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={onSave} disabled={!dirty || save.isPending || confirming}>
            {save.isPending && <Spinner aria-hidden="true" />}
            {save.isPending ? "Saving…" : "Save changes"}
          </Button>
        </div>
      </footer>
    </div>
  );
}
