"use client";

import { Suspense } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Landmark } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { LoadingBlock, ErrorState } from "@/components/fp/states";
import { EmptyState } from "@/components/fp/empty-state";
import { AccountList } from "@/components/accounts/account-list";
import { AccountDetail } from "@/components/accounts/account-detail";
import { api, screensApi } from "@/lib/api";
import { amount } from "@/lib/format";
import { useMediaQuery } from "@/hooks/use-media-query";

function AccountsScreen() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const desktop = useMediaQuery("(min-width: 768px)", true);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: screensApi.accounts });
  const month = useQuery({ queryKey: ["month-summary"], queryFn: screensApi.monthSummary });
  const reconcile = useQuery({ queryKey: ["reconcile-status"], queryFn: () => screensApi.reconcileStatus(6) });
  const txs = useQuery({ queryKey: ["transactions", "accounts-screen"], queryFn: () => screensApi.transactionsFull(300) });
  const overview = useQuery({ queryKey: ["overview"], queryFn: api.overview });

  if (accounts.isLoading) {
    return (
      <LoadingBlock className="grid gap-4 md:grid-cols-12">
        <Skeleton className="h-72 rounded-xl md:col-span-5" />
        <Skeleton className="h-96 rounded-xl md:col-span-7" />
      </LoadingBlock>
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
    <div className="flex flex-col gap-4">
      <p className="type-meta -mt-3 text-muted-foreground md:-mt-4">
        {list.length} accounts{overview.data ? `, net worth ${amount(overview.data.net_worth)}` : ""}
      </p>
      <div className="grid gap-4 md:grid-cols-12 md:items-start">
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
