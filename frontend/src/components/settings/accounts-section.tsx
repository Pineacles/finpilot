"use client";

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Landmark } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, SettingsCard, selectClass } from "@/components/settings/fields";
import { api, type CreditCardAccount } from "@/lib/api";
import { payerAccounts } from "@/lib/settings-logic";
import type { AccountLite } from "@/lib/settings-api";
import { useCardsQuery, useSetCardAccount, useSettingsAccountsQuery, settingsKeys } from "@/hooks/use-settings-data";

const DEFAULT_PATTERNS = ["cembra", "cumulus", "migros bank cumulus", "viseca payment services", "viseca card services"];

function CardRow({ card, accounts, payerId }: { card: CreditCardAccount; accounts: AccountLite[]; payerId: string | null }) {
  const qc = useQueryClient();
  const setAccount = useSetCardAccount();
  const [patterns, setPatterns] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const shown = patterns ?? (card.settlement_patterns ?? []).join(", ");
  const payers = payerAccounts(accounts);

  const savePatterns = async (reset: boolean) => {
    setSaving(true);
    try {
      const list = reset ? [] : shown.split(",").map((s) => s.trim()).filter(Boolean);
      await api.updateSettlementPatterns(card.id, list.length ? list : null);
      await qc.invalidateQueries({ queryKey: settingsKeys.cards() });
      setPatterns(null);
      toast.add({ title: reset ? "Keywords reset" : "Keywords saved", type: "success", timeout: 3000 });
    } catch (err) {
      toast.add({ title: "Could not save the keywords", description: err instanceof Error ? err.message : undefined, type: "error" });
    } finally {
      setSaving(false);
    }
  };

  return (
    <li className="flex flex-col gap-3 rounded-lg border border-border p-3.5">
      <p className="text-[14px] font-[600]">{card.name} <span className="type-meta font-normal text-muted-foreground">{card.currency}</span></p>
      <Field label="Paid from" hint="The bank account that settles this card's bill. The bill counts as a transfer, never as spending.">
        {(p) => (
          <select
            {...p}
            className={selectClass}
            value={payerId ?? ""}
            disabled={setAccount.isPending}
            onChange={(e) =>
              setAccount.mutate(
                { cardId: card.id, accountId: e.target.value || null },
                {
                  onSuccess: () => toast.add({ title: "Bill account saved", type: "success", timeout: 3000 }),
                  onError: (err) => toast.add({ title: "Could not save", description: err.message, type: "error" }),
                },
              )
            }
          >
            <option value="">Not set</option>
            {payers.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        )}
      </Field>
      <Field label="Bill keywords" hint={`Words that identify the card issuer in the bank statement, comma separated. Empty uses the defaults: ${DEFAULT_PATTERNS.join(", ")}.`}>
        {(p) => <Input {...p} value={shown} onChange={(e) => setPatterns(e.target.value)} placeholder="cembra, cumulus" />}
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={saving || patterns === null} onClick={() => void savePatterns(false)}>Save keywords</Button>
        {(card.settlement_patterns?.length ?? 0) > 0 && (
          <Button size="sm" variant="outline" disabled={saving} onClick={() => void savePatterns(true)}>Reset to defaults</Button>
        )}
      </div>
    </li>
  );
}

export function AccountsSection() {
  const cards = useCardsQuery();
  const accounts = useSettingsAccountsQuery();
  const loading = cards.isPending || accounts.isPending;
  const failed = cards.isError || accounts.isError;
  const list = accounts.data ?? [];
  const payerOf = (id: string) => list.find((a) => a.id === id)?.settlement_account_id ?? null;

  return (
    <SettingsCard
      id="accounts"
      icon={Landmark}
      title="Accounts"
      description="Which bank account pays each card. Balances and manual values live on the Accounts screen."
      action={<Button variant="outline" size="sm" nativeButton={false} render={<Link href="/accounts" />}>Open accounts</Button>}
    >
      {failed ? (
        <ErrorState title="Accounts could not be loaded" message="Reload the page to try again." onRetry={() => { void cards.refetch(); void accounts.refetch(); }} />
      ) : loading ? (
        <LoadingBlock><Skeleton className="h-40" /></LoadingBlock>
      ) : (cards.data ?? []).length === 0 ? (
        <EmptyState icon={Landmark} title="No credit cards yet" description="Import a card statement and the card appears here, so you can say which bank account pays it." />
      ) : (
        <ul className="flex flex-col gap-3">
          {(cards.data ?? []).map((c) => <CardRow key={c.id} card={c} accounts={list} payerId={payerOf(c.id)} />)}
        </ul>
      )}
    </SettingsCard>
  );
}
