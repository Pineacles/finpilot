"use client";

import { Landmark, CreditCard, PiggyBank, TrendingUp, Wallet, type LucideIcon } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Money } from "@/components/fp/money";
import { CardHeading, IconChip } from "@/components/fp/card-heading";
import { accountKind, listBalance } from "@/lib/accounts";
import type { AccountRow } from "@/lib/finance-types";
import { accountChipKind } from "@/lib/tone";
import { cn } from "@/lib/utils";

const ICONS: Record<string, LucideIcon> = {
  bank: Landmark,
  credit_card: CreditCard,
  savings: PiggyBank,
  brokerage: TrendingUp,
};

export function AccountIcon({ type }: { type: string }) {
  return <IconChip icon={ICONS[type] ?? Wallet} kind={accountChipKind(type)} />;
}

/** Every account with its balance. A card shows what is owed. Rows are buttons, the selected one wears the accent. */
export function AccountList({
  accounts,
  selectedId,
  onSelect,
}: {
  accounts: AccountRow[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <Card>
      <CardHeading icon={Landmark} kind="bank" title="Accounts" />
      <ul className="flex flex-col px-[calc(var(--card-spacing)-10px)]">
        {accounts.map((a) => {
          const value = listBalance(a);
          const selected = a.id === selectedId;
          return (
            <li key={a.id} className="[&+li]:border-t [&+li]:border-border/60 [&:has(+li_[aria-current=true])]:border-transparent [li:has([aria-current=true])+li]:border-transparent">
              <button
                type="button"
                aria-current={selected ? "true" : undefined}
                onClick={() => onSelect(a.id)}
                className={cn(
                  "press flex min-h-[56px] w-full items-center gap-3 rounded-2xl px-2.5 py-2 text-left outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-[-2px] focus-visible:outline-ring",
                  selected ? "bg-accent" : "hover:bg-muted/60",
                )}
              >
                <AccountIcon type={a.type} />
                <span className="flex min-w-0 flex-1 flex-col">
                  <span className="truncate text-[14px] font-semibold" translate="no">
                    {a.name}
                  </span>
                  <span className="type-meta text-muted-foreground">{accountKind(a.type)}{a.held?.basis === "paid_in" ? ", paid in" : ""}</span>
                </span>
                <Money value={value} size="row" tone={value < 0 ? "loss" : "foreground"} />
              </button>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
