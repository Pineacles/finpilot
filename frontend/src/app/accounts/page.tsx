"use client";

import { Suspense } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Landmark } from "lucide-react";
import { ErrorState } from "@/components/fp/states";
import { AccountsSkeleton } from "@/components/fp/page-skeletons";
import { EmptyState } from "@/components/fp/empty-state";
import { AccountList } from "@/components/accounts/account-list";
import { AccountDetail } from "@/components/accounts/account-detail";
import { screensApi } from "@/lib/api";
import { useMediaQuery } from "@/hooks/use-media-query";

function AccountsScreen() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const desktop = useMediaQuery("(min-width: 768px)", true);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: screensApi.accounts });
  const month = useQuery({ queryKey: ["month-summary"], queryFn: screensApi.monthSummary });
  const reconcile = useQuery({ queryKey: ["reconcile-status"], queryFn: () => screensApi.reconcileStatus(6) });
  // Only the open account's own payments (the server filters), not the latest of every account.
  const all = accounts.data ?? [];
  const wanted = params.get("account");
  const openId = (all.find((a) => a.id === wanted) ?? (desktop ? (all.find((a) => a.type === "credit_card") ?? all[0]) : undefined))?.id;
  const txs = useQuery({
    queryKey: ["transactions", "accounts-screen", openId],
    queryFn: () => screensApi.transactionsFull(300, openId),
    // Only a card needs rows beyond the five shown: its cycle total adds up payments since the statement.
    enabled: !!openId && all.find((a) => a.id === openId)?.type === "credit_card",
    placeholderData: keepPreviousData,
  });

  if (accounts.isLoading) {
    return (
      <AccountsSkeleton />
    );
  }
  if (accounts.isError || !accounts.data) {
    return <ErrorState title="Accounts could not be loaded" message="Nothing is shown until they load." onRetry={() => accounts.refetch()} />;
  }
  const list = accounts.data;
  if (list.length === 0) {
    return <EmptyState icon={Landmark} title="Import a statement to see your accounts" description="Accounts appear when you import your first statement." />;
  }

  const requested = params.get("account");
  const fallback = list.find((a) => a.type === "credit_card") ?? list[0];
  const selected = list.find((a) => a.id === requested) ?? (desktop ? fallback : null);

  function select(id: string) {
    const next = new URLSearchParams(params.toString());
    next.set("account", id);
    router.push(`${pathname}?${next.toString()}`, { scroll: false });
  }
  function back() {
    router.push(pathname, { scroll: false });
  }

  const showList = desktop || !selected;
  const showDetail = !!selected && (desktop || !!requested);
  return (
    <div className="content-in flex flex-col gap-4">
      <div className="stagger grid grid-cols-1 gap-4 md:grid-cols-12 md:items-start">
        {showList && (
          <div className="md:col-span-5 xl:col-span-4">
            <AccountList accounts={list} selectedId={selected?.id ?? null} onSelect={select} />
          </div>
        )}
        {showDetail && selected && (
          <div className="md:col-span-7 xl:col-span-8">
            <AccountDetail
              account={selected}
              accounts={list}
              bill={month.data?.cards.find((c) => c.account_id === selected.id)}
              reconcile={reconcile.data?.find((r) => r.account_id === selected.id)}
              transactions={txs.data ?? []}
              onBack={desktop ? undefined : back}
            />
          </div>
        )}
      </div>
    </div>
  );
}

export default function AccountsPage() {
  return (
    <Suspense>
      <AccountsScreen />
    </Suspense>
  );
}
