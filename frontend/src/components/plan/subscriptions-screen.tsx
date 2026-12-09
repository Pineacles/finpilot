"use client";

import { useState } from "react";
import { AlertTriangle, ArrowUpRight, Ban, Check, EyeOff, Repeat, Undo2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { Money } from "@/components/fp/money";
import { Refreshing } from "@/components/fp/refreshing";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { useSubscriptionDecision, useSubscriptions } from "@/hooks/use-subscriptions";
import { amount, fullDate } from "@/lib/format";
import {
  groupSubscriptions, leadTotal, periodWord, priceChangeLabel,
  type Subscription, type SubscriptionDecision,
} from "@/lib/subscriptions";

type Decide = (s: Subscription, status: SubscriptionDecision) => void;

/** Subscriptions: recurring charges found in the transactions, with what they cost a month and a year,
 *  the next expected charge and price changes. Confirm, ignore or mark one cancelled. */
export function SubscriptionsScreen() {
  const query = useSubscriptions();
  const decision = useSubscriptionDecision();
  const [busy, setBusy] = useState<string | null>(null);

  const decide: Decide = (s, status) => {
    setBusy(s.key);
    decision.mutate(
      { key: s.key, status },
      {
        onSuccess: () => {
          const words: Record<SubscriptionDecision, string> = { confirmed: "confirmed", ignored: "ignored", cancelled: "marked cancelled", suggested: "back in the list" };
          toast.add({ title: `${s.merchant} ${words[status]}`, type: "success", timeout: 3500 });
        },
        onError: (e) => toast.add({ title: e instanceof Error ? e.message : "That did not work. Try again.", type: "error", timeout: 5000 }),
        onSettled: () => setBusy(null),
      },
    );
  };

  if (query.isError && !query.data) return <ErrorState title="Subscriptions could not be loaded" onRetry={() => query.refetch()} />;
  if (!query.data) {
    return (
      <LoadingBlock>
        <div className="flex flex-col gap-4">
          <div className="h-28 rounded-xl border border-border" />
          <SkeletonRows count={5} />
        </div>
      </LoadingBlock>
    );
  }

  const { subscriptions, totals } = query.data;
  const groups = groupSubscriptions(subscriptions);
  const lead = leadTotal(totals);
  const others = totals.filter((t) => t !== lead);

  return (
    <Refreshing active={query.isFetching && !query.isLoading}>
      <div className="stagger flex flex-col gap-4">
      <Card>
        <CardHeading icon={Repeat} kind="bills" title="What subscriptions cost" description="Recurring charges found in your transactions. Nothing is stored about them except what you decide." />
        <CardContent>
          {lead ? (
            <div className="flex flex-wrap items-end gap-x-8 gap-y-3">
              <div className="flex flex-col">
                <span className="type-meta text-muted-foreground">A month</span>
                <Money value={lead.monthly} size="lg" currency={lead.currency} />
              </div>
              <div className="flex flex-col">
                <span className="type-meta text-muted-foreground">A year</span>
                <Money value={lead.yearly} size="lg" currency={lead.currency} />
              </div>
              <span className="type-meta pb-1 text-muted-foreground">{lead.count} {lead.count === 1 ? "subscription" : "subscriptions"}{others.length > 0 ? `, plus ${others.map((t) => `${t.currency} ${amount(t.monthly)} a month`).join(", ")}` : ""}</span>
            </div>
          ) : (
            <p className="type-meta text-muted-foreground">Nothing counted yet.</p>
          )}
        </CardContent>
      </Card>

      {subscriptions.length === 0 ? (
        <EmptyState
          icon={Repeat}
          title="No subscriptions found"
          description="A subscription shows up after the same merchant charged a similar amount three times at a regular interval, or twice a year apart. Import more statements to find them."
        />
      ) : (
        <>
          {groups.attention.length > 0 && <Section title="Needs a look" icon={AlertTriangle} items={groups.attention} busy={busy} decide={decide} />}
          {groups.active.length > 0 && <Section title="Subscriptions" icon={Repeat} items={groups.active} busy={busy} decide={decide} />}
          {groups.stopped.length > 0 && <Section title="Looks stopped" icon={Ban} items={groups.stopped} busy={busy} decide={decide} note="No charge for two periods. They are not counted above." />}
          {groups.cancelled.length > 0 && <Section title="Cancelled" icon={Ban} items={groups.cancelled} busy={busy} decide={decide} />}
          {groups.ignored.length > 0 && <Section title="Ignored" icon={EyeOff} items={groups.ignored} busy={busy} decide={decide} note="Not counted. Restore one if it was a mistake." />}
        </>
      )}
      </div>
    </Refreshing>
  );
}

function Section({ title, icon, items, busy, decide, note }: { title: string; icon: typeof Repeat; items: Subscription[]; busy: string | null; decide: Decide; note?: string }) {
  return (
    <Card>
      <CardHeading icon={icon} title={title} description={note} />
      <CardContent>
        <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
          {items.map((s) => <Row key={s.key} s={s} busy={busy === s.key} decide={decide} />)}
        </ul>
      </CardContent>
    </Card>
  );
}

function Row({ s, busy, decide }: { s: Subscription; busy: boolean; decide: Decide }) {
  const dim = s.status === "ignored" || s.status === "cancelled" || s.stopped;
  return (
    <li className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:gap-4">
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className={`truncate text-[14.5px] font-semibold leading-tight ${dim ? "text-muted-foreground" : ""}`} translate="no">{s.merchant}</span>
          {s.status === "confirmed" && <Badge variant="ok"><Check aria-hidden="true" />Confirmed</Badge>}
          {s.price_change && s.status !== "ignored" && (
            <Badge variant={s.price_change.pct >= 0 ? "warn" : "ok"}><ArrowUpRight aria-hidden="true" className={s.price_change.pct < 0 ? "rotate-90" : ""} />{priceChangeLabel(s.price_change)}</Badge>
          )}
          {s.charged_after_cancel && <Badge variant="bad"><AlertTriangle aria-hidden="true" />Still charged</Badge>}
          {s.late && !s.stopped && s.status !== "cancelled" && s.status !== "ignored" && <Badge variant="warn">Late</Badge>}
        </div>
        <span className="type-meta text-muted-foreground">
          {s.currency} {amount(s.amount)} {periodWord(s.frequency)}
          {s.status === "cancelled" && s.cancelled_on ? `, cancelled ${fullDate(s.cancelled_on)}` : s.stopped ? `, last charge ${fullDate(s.last_date)}` : `, next around ${fullDate(s.next_expected)}`}
          {s.price_change && s.status !== "ignored" ? `, changed from ${amount(s.price_change.previous)} on ${fullDate(s.price_change.since)}` : ""}
        </span>
      </div>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-end sm:gap-3">
        <span className="flex flex-col items-start whitespace-nowrap sm:items-end">
          <Money value={s.monthly_cost} size="row" currency={false} className={dim ? "text-muted-foreground" : ""} />
          <span className="type-caption text-muted-foreground">a month, {s.currency} {amount(s.yearly_cost)} a year</span>
        </span>
        <span className="flex shrink-0 flex-wrap items-center gap-1 sm:flex-nowrap">
          {busy && <Spinner aria-hidden="true" />}
          {s.status === "suggested" && <Button size="sm" variant="outline" disabled={busy} onClick={() => decide(s, "confirmed")} aria-label={`Confirm ${s.merchant}`}><Check aria-hidden="true" />Confirm</Button>}
          {(s.status === "suggested" || s.status === "confirmed") && !s.stopped && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide(s, "cancelled")} aria-label={`Mark ${s.merchant} cancelled`}><Ban aria-hidden="true" />Cancelled</Button>
          )}
          {(s.status === "suggested" || s.status === "confirmed") && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide(s, "ignored")} aria-label={`Ignore ${s.merchant}`}><EyeOff aria-hidden="true" />Ignore</Button>
          )}
          {(s.status === "ignored" || s.status === "cancelled") && (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide(s, "suggested")} aria-label={`Restore ${s.merchant}`}><Undo2 aria-hidden="true" />Restore</Button>
          )}
        </span>
      </div>
    </li>
  );
}
