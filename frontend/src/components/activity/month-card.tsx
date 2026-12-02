"use client";

import Link from "next/link";
import { CalendarDays, Inbox } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { CardHeading } from "@/components/fp/card-heading";
import { Money } from "@/components/fp/money";
import { CardGapNote } from "@/components/fp/card-gap-note";
import { monthLabel } from "@/components/activity/filter-bar";
import type { MonthTotals } from "@/lib/activity";

function Line({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <dt className="type-meta text-muted-foreground">{label}</dt>
      <dd className="m-0">{children}</dd>
    </div>
  );
}

/** Desktop side card: what the month holds, with the card-bill rule in one sentence. */
export function MonthCard({ month, totals }: { month: string; totals: MonthTotals }) {
  return (
    <Card>
      <CardHeading icon={CalendarDays} title={monthLabel(month).split(" ")[0]} />
      <CardContent>
        <dl className="m-0 flex flex-col">
          <Line label="Spent, incl. pending"><Money value={totals.spent} size="body" /></Line>
          <Line label="Pending"><Money value={totals.pending} size="body" state="pending" /></Line>
          <Line label="Money in"><Money value={totals.income} size="body" state="income" /></Line>
          <Line label="Transfers, not counted"><Money value={totals.transfers} size="body" tone="muted" /></Line>
        </dl>
        <CardGapNote month={month} className="mt-3" />
        <p className="mt-3 type-meta text-muted-foreground">
          Card purchases count on the day you buy. The card bill is a transfer from your bank to the card.
        </p>
      </CardContent>
    </Card>
  );
}

export function ReviewCard({ count }: { count: number }) {
  return (
    <Card>
      <CardHeading icon={Inbox} title="To review" />
      <CardContent className="flex flex-col gap-3">
        <p className="type-meta text-muted-foreground">
          {count === 0 ? "Nothing is waiting for a decision." : `${count} ${count === 1 ? "item needs" : "items need"} a decision before ${count === 1 ? "it counts" : "they count"}.`}
        </p>
        <Button variant="outline" nativeButton={false} render={<Link href="/review" />}>Open review</Button>
      </CardContent>
    </Card>
  );
}
