"use client";

import { useEffect, useState } from "react";
import { Banknote, FileText, Inbox, Mail, Repeat, Scale, Settings2, Split, Trash2, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { Money } from "@/components/fp/money";
import { useTransactionDetail } from "@/hooks/use-screen-data";
import { ApiError } from "@/lib/api";
import { fullDate, dayMonth, time } from "@/lib/format";
import { describeReview, type ReviewActionId } from "@/lib/review";
import { screenApi } from "@/lib/screen-api";
import { cn } from "@/lib/utils";
import type { ReviewItem } from "@/lib/types";

const ICON: Record<string, LucideIcon> = {
  batch: FileText,
  card_statement: Banknote,
  transaction: Split,
  deleted_transaction: Trash2,
  expired_pending: Repeat,
  notification: Mail,
  balance_observation: Scale,
  rule: Settings2,
  mail_connection: Mail,
};

export interface DecisionResult {
  /** What the toast says. */
  message: string;
  /** Present when the decision can be taken back. */
  undo?: () => Promise<unknown>;
}

export interface ReviewCardProps {
  item: ReviewItem;
  accounts: ReadonlyMap<string, string>;
  accountOptions: { id: string; name: string }[];
  active: boolean;
  collapsed: boolean;
  /** Called after the API accepted the decision. */
  onDecided: (item: ReviewItem, result: DecisionResult) => void;
  onFocus: () => void;
  registerRunner: (id: string, run: ((action: ReviewActionId) => void) | null) => void;
}

function whenText(iso: string | null): string {
  return iso ? `${dayMonth(iso)} ${time(iso)}` : "";
}

export function ReviewCard({ item, accounts, accountOptions, active, collapsed, onDecided, onFocus, registerRunner }: ReviewCardProps) {
  const view = describeReview(item);
  const detail = useTransactionDetail(view.transactionBacked ? item.id : null);
  const [busy, setBusy] = useState<ReviewActionId | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [duplicate, setDuplicate] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [accountId, setAccountId] = useState("");
  const Icon = ICON[item.kind] ?? Inbox;

  const run = async (action: ReviewActionId, extra?: { confirmDuplicate?: boolean }) => {
    if (busy) return;
    if (action === "assign_account" && !choosing) { setChoosing(true); return; }
    setBusy(action);
    setError(null);
    try {
      let result: DecisionResult;
      switch (action) {
        case "swap_match": await screenApi.swapMatch(item.id); result = { message: "Matched" }; break;
        case "accept_difference": await screenApi.acceptDifference(item.id, "Accepted in review", item.difference); result = { message: "Difference accepted" }; break;
        case "resolve": await screenApi.resolveCardStatement(item.id); result = { message: "Bill accepted" }; break;
        case "restore":
          await screenApi.restore(item.id, extra?.confirmDuplicate);
          result = { message: "Transaction restored", undo: () => screenApi.deleteTx(item.id) };
          break;
        case "move_to_booked": await screenApi.moveToBooked(item.id); result = { message: "Moved to the booked transaction" }; break;
        case "reparse": {
          const r = await screenApi.reparseNotification(item.id);
          result = { message: r.status === "unparsed" ? "Still could not read it" : "Notification read" };
          if (r.status === "unparsed") { setBusy(null); setError("It still could not be read. Dismiss it if there is nothing to book."); return; }
          break;
        }
        case "assign_account": await screenApi.assignNotification(item.id, accountId); result = { message: "Account assigned" }; break;
        case "dismiss":
          if (item.kind === "notification") await screenApi.dismissNotification(item.id);
          else await screenApi.dismissFlag(item.id);
          result = { message: "Dismissed" };
          break;
      }
      onDecided(item, result);
    } catch (e) {
      setBusy(null);
      if (action === "restore" && e instanceof ApiError && e.status === 409) {
        setDuplicate(true);
        setError("A booked transaction for the same payment already exists. Restore it anyway?");
        return;
      }
      setError(e instanceof Error ? e.message : "That did not work. Try again.");
    }
  };

  // Keyboard shortcuts call the current runner (A accepts, D dismisses).
  useEffect(() => {
    registerRunner(item.id, (a) => void run(a));
    return () => registerRunner(item.id, null);
  });

  const d = detail.data;
  const title = view.title ?? d?.merchant ?? null;
  const accountName = (d ? accounts.get(d.account_id) : null) ?? (item.account_id ? accounts.get(item.account_id) : null) ?? null;
  const when = item.kind === "transaction" || view.transactionBacked ? (d ? fullDate(d.date) : "") : whenText(item.occurred_at);
  const figure = d ? d.amount : item.difference;

  return (
    <div
      className={cn("grid transition-[grid-template-rows,opacity] duration-200 ease-out motion-reduce:transition-none", collapsed ? "grid-rows-[0fr] opacity-0" : "grid-rows-[1fr]")}
      aria-hidden={collapsed}
    >
      <div className="min-h-0 overflow-hidden">
      <div className="pb-4">
      <article
        tabIndex={-1}
        data-review-id={item.id}
        onFocus={onFocus}
        aria-label={`${view.tag}: ${title ?? "item"}`}
        className={cn("surface overflow-hidden rounded-[20px] outline-none", active && "ring-2 ring-inset ring-ring/60")}
      >
        <div className="flex flex-col gap-3 p-4 md:p-5">
          <div className="flex items-start gap-3">
            <span className="tone-chip mt-0.5 size-10 shrink-0 rounded-[11px]" aria-hidden="true"><Icon className="size-[18px]" /></span>
            <div className="flex min-w-0 flex-1 flex-col gap-0.5">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="inline-flex h-[22px] items-center rounded-full bg-muted px-2 text-[11.5px] font-semibold text-foreground">{view.tag}</span>
                <span className="type-meta text-muted-foreground">{when}</span>
              </div>
              {title ? <h3 className="truncate pt-1 text-[14.5px] font-[650]" translate="no">{title}</h3> : <Skeleton className="mt-1.5 h-4 w-40" />}
              {accountName && <p className="type-meta text-muted-foreground">{accountName}</p>}
            </div>
            {figure !== null && figure !== undefined && (
              <Money value={figure} size="row" state={d && d.amount > 0 ? "income" : "booked"} className="shrink-0 pt-0.5" />
            )}
          </div>

          <p className="rounded-xl bg-muted px-3.5 py-2.5 text-[13.5px]">{view.explanation}</p>

          {choosing && (
            <div className="flex flex-col gap-1.5">
              <label htmlFor={`acc-${item.id}`} className="type-meta font-semibold">Which account does it belong to?</label>
              <select
                id={`acc-${item.id}`}
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
                className="h-11 rounded-lg border border-input bg-card px-3 text-base outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/25 md:h-10 md:text-sm"
              >
                <option value="">Choose an account</option>
                {accountOptions.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
              </select>
            </div>
          )}

          {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}

          {view.actions.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              {view.actions.map((a, i) => {
                const first = i === 0 && a.id !== "dismiss";
                const label = a.id === "restore" && duplicate ? "Restore anyway" : a.id === "assign_account" && choosing ? "Assign" : a.label;
                return (
                  <Button
                    key={a.id}
                    variant={a.id === "dismiss" ? "ghost" : first ? "default" : "outline"}
                    disabled={busy !== null || (a.id === "assign_account" && choosing && !accountId)}
                    onClick={() => void run(a.id, { confirmDuplicate: a.id === "restore" && duplicate })}
                  >
                    {busy === a.id && <Spinner aria-hidden="true" />}
                    {label}
                  </Button>
                );
              })}
            </div>
          )}
        </div>
      </article>
      </div>
      </div>
    </div>
  );
}
