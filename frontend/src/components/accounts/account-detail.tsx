"use client";

import { useState } from "react";
import Link from "next/link";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { screenApi } from "@/lib/screen-api";
import { ArrowLeftRight, ChevronLeft, Repeat } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { StatusBadge } from "@/components/fp/status-badge";
import { AccountIcon } from "@/components/accounts/account-list";
import { PaidFromDialog } from "@/components/accounts/paid-from-dialog";
import { HeldValueCard } from "@/components/accounts/held-value-card";
import { StatementsCard } from "@/components/accounts/statements-card";
import { accountKind, cycleSpent, listBalance } from "@/lib/accounts";
import { amount, listDate } from "@/lib/format";
import { monthLong } from "@/lib/plan";
import type { AccountReconcile, AccountRow, CardBill, TxRow } from "@/lib/finance-types";

function Initial({ name }: { name: string }) {
  return (
    <span className="grid size-9 shrink-0 place-items-center rounded-full bg-muted text-[14px] font-semibold text-foreground" aria-hidden="true">
      {name.trim().charAt(0).toUpperCase()}
    </span>
  );
}

function LatestOnAccount({ account, label }: { account: AccountRow; label: string }) {
  // Five rows are shown, five are asked for (newest first, the server filters by account).
  const latest = useQuery({
    queryKey: ["transactions", "account-latest", account.id],
    queryFn: () => screenApi.activity({ account_id: account.id, limit: 5 }),
    placeholderData: keepPreviousData,
  });
  const rows = (latest.data ?? []) as unknown as TxRow[];
  return (
    <Card>
      <CardHeading
        icon={ArrowLeftRight}
        title={label}
        action={
          <Link href={`/transactions?account=${encodeURIComponent(account.id)}`} className="type-meta font-semibold text-accent-foreground underline-offset-4 hover:underline">
            All
          </Link>
        }
      />
      {rows.length === 0 ? (
        <CardContent>
          <p className="type-meta text-muted-foreground">Nothing booked here yet.</p>
        </CardContent>
      ) : (
        <ul className="flex flex-col px-(--card-spacing)">
          {rows.map((t) => {
            const pending = t.status === "pending";
            const transfer = t.kind === "transfer" || t.kind === "settlement";
            return (
              <li key={t.id} className="flex min-h-[52px] items-center gap-3 border-t border-border/60 py-2 first:border-t-0">
                <Initial name={t.merchant} />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-[14px] font-semibold" translate="no">
                    {t.merchant}
                  </span>
                  <span className="type-meta flex items-center gap-1.5 text-muted-foreground">
                    {t.category_name && (
                      <>
                        <span className="tone-dot" data-tone="cm" aria-hidden="true" />
                        {t.category_name},{" "}
                      </>
                    )}
                    {listDate(t.date)}
                  </span>
                </span>
                <span className="flex flex-col items-end gap-1">
                  <Money
                    value={t.amount}
                    size="row"
                    state={pending ? "pending" : transfer ? "transfer" : t.amount > 0 ? "income" : t.amount_estimated ? "estimate" : "booked"}
                  />
                  {pending && <StatusBadge status="pending" className="h-5" />}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function CardFigures({
  card,
  bill,
  reconcile,
  transactions,
  banks,
}: {
  card: AccountRow;
  bill: CardBill | undefined;
  reconcile: AccountReconcile | undefined;
  transactions: TxRow[];
  banks: AccountRow[];
}) {
  const [dialog, setDialog] = useState(false);
  const newest = reconcile?.statements[0];
  const since = newest?.period_end ?? null;
  const cycle = cycleSpent(transactions, card.id, since);
  const owed = bill?.owed ?? card.owed ?? 0;
  const pendingOwed = bill?.owed_pending ?? card.owed_pending ?? 0;
  const estimated = bill?.owed_estimated ?? card.owed_estimated ?? 0;
  const payer = banks.find((b) => b.id === card.settlement_account_id);
  return (
    <>
      <CardContent className="flex flex-col gap-4">
        <div className="grid grid-cols-2 gap-4">
          <div className="flex flex-col gap-1">
            <span className="type-meta text-muted-foreground">Spent this cycle</span>
            <Money value={cycle.total} size="md" currency="CHF" />
            <span className="type-caption text-muted-foreground">{cycle.pending > 0 ? `${amount(cycle.pending)} pending` : "No pending purchases"}</span>
          </div>
          <div className="flex flex-col gap-1">
            <span className="type-meta text-muted-foreground">Bill owed</span>
            <Money value={owed} size="md" currency="CHF" />
            <span className="type-caption text-muted-foreground">
              {newest?.period_end ? `${monthLong(newest.period_end.slice(0, 7))} statement` : "No statement yet"}
              {pendingOwed > 0 ? `, ${amount(pendingOwed)} pending` : ""}
              {estimated > 0 ? `, ${amount(estimated)} estimated` : ""}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-3 rounded-2xl border border-border p-3.5">
          <Repeat className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <div className="flex min-w-0 flex-1 flex-col">
            <span className="text-[14px] font-semibold">
              {payer ? (
                <>
                  Paid from <span translate="no">{payer.name}</span>
                </>
              ) : (
                "Paid from: not set"
              )}
            </span>
            <span className="type-meta text-muted-foreground">Direct debit on the due date. Booked as a transfer, not spending.</span>
          </div>
          <Button variant="outline" size="sm" onClick={() => setDialog(true)}>
            Change
          </Button>
        </div>
        <p className="type-caption text-muted-foreground">Spent this cycle and the bill are never added: a purchase is spending on the day it is made.</p>
      </CardContent>
      {dialog && <PaidFromDialog key={card.settlement_account_id ?? "none"} card={card} banks={banks} open={dialog} onOpenChange={setDialog} />}
    </>
  );
}

/** One account: its header, the card figures when it is a card, the statements check and its latest rows. */
export function AccountDetail({
  account,
  accounts,
  bill,
  reconcile,
  transactions,
  onBack,
}: {
  account: AccountRow;
  accounts: AccountRow[];
  bill: CardBill | undefined;
  reconcile: AccountReconcile | undefined;
  transactions: TxRow[];
  onBack?: () => void;
}) {
  const isCard = account.type === "credit_card";
  const value = listBalance(account);
  const banks = accounts.filter((a) => a.type === "bank");
  return (
    <div className="flex flex-col gap-4">
      <Card>
        <div className="flex items-center gap-3 px-(--card-spacing)">
          {onBack && (
            <Button variant="outline" size="icon" aria-label="Back to accounts" onClick={onBack} className="md:hidden">
              <ChevronLeft aria-hidden="true" />
            </Button>
          )}
          <AccountIcon type={account.type} />
          <div className="flex min-w-0 flex-1 flex-col">
            <h2 className="type-card-title truncate" translate="no">
              {account.name}
            </h2>
            <span className="type-meta text-muted-foreground">
              {accountKind(account.type)}
              {isCard ? `, balance ${amount(value)}` : ""}
            </span>
          </div>
          {!isCard && <Money value={value} size="md" currency={account.currency} />}
        </div>
        {isCard && <CardFigures card={account} bill={bill} reconcile={reconcile} transactions={transactions} banks={banks} />}
      </Card>
      {account.held && <HeldValueCard account={account} />}
      {account.type !== "brokerage" && <StatementsCard account={reconcile} />}
      <LatestOnAccount account={account} label={isCard ? "Latest on this card" : "Latest on this account"} />
      {account.type === "brokerage" && !account.held && (
        <EmptyState
          icon={ArrowLeftRight}
          title="Holdings live on the Portfolio page"
          action={
            <Button nativeButton={false} render={<Link href="/portfolio" />} size="sm">
              Open the portfolio
            </Button>
          }
        />
      )}
    </div>
  );
}
