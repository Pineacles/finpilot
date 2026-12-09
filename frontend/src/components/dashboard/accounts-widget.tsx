"use client";

import Link from "next/link";
import { CreditCard, Landmark, LineChart, PiggyBank, type LucideIcon } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { SkeletonRows } from "@/components/fp/empty-state";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { useOverviewQuery } from "@/hooks/queries";
import { accountChipKind } from "@/lib/tone";
import { cn } from "@/lib/utils";

const KIND: Record<string, { label: string; icon: LucideIcon }> = {
  bank: { label: "Bank account", icon: Landmark },
  checking: { label: "Bank account", icon: Landmark },
  savings: { label: "Savings account", icon: PiggyBank },
  credit_card: { label: "Credit card", icon: CreditCard },
  card: { label: "Credit card", icon: CreditCard },
  brokerage: { label: "Depot", icon: LineChart },
  depot: { label: "Depot", icon: LineChart },
  investment: { label: "Depot", icon: LineChart },
};

function kindOf(type: string) {
  return KIND[type] ?? { label: type.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()), icon: Landmark };
}

/** Accounts with their balances, icon chips in the account kind colour. Corrections to a balance live on Accounts. */
export function AccountsWidget() {
  const { data, isLoading, isError, refetch } = useOverviewQuery();
  const accounts = data?.accounts ?? [];

  return (
    <Card className="h-full">
      <CardHeading
        icon={Landmark}
        kind="bank"
        title="Accounts"
        action={<Link href="/accounts" className="type-meta font-semibold text-primary underline-offset-2 hover:underline">All accounts</Link>}
      />
      <CardContent>
        {isError ? (
          <ErrorState title="Accounts could not be loaded" onRetry={() => refetch()} />
        ) : isLoading ? (
          <LoadingBlock><SkeletonRows count={3} /></LoadingBlock>
        ) : accounts.length === 0 ? (
          <EmptyState icon={Landmark} title="No accounts yet. Import a statement to create one." className="border-0 p-2" />
        ) : (
          <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
            {accounts.map((a) => {
              const { label, icon: Icon } = kindOf(a.type);
              return (
                <li key={a.id} className="relative flex min-h-[52px] items-center gap-3 py-2 transition-colors hover:bg-muted/50">
                  <span className="tone-chip size-9 shrink-0" data-kind={accountChipKind(a.type)} aria-hidden="true"><Icon className="size-4" /></span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <Link href={`/accounts?account=${encodeURIComponent(a.id)}`} className="truncate text-[14px] font-semibold leading-tight after:absolute after:inset-0 after:content-['']" translate="no">{a.name}</Link>
                    <span className="type-meta text-muted-foreground">{a.basis === "paid_in" ? `${label}, paid in` : label}</span>
                  </span>
                  {a.balance === null ? (
                    <span className="type-meta text-muted-foreground">No value yet</span>
                  ) : (
                    <Money value={a.balance} size="row" className={cn(a.type === "credit_card" && "text-foreground")} />
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
