"use client";

import Link from "next/link";
import { ShieldCheck } from "lucide-react";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { reconcileReason, reconcileWord } from "@/lib/accounts";
import { amount, dayMonth, fullDate } from "@/lib/format";
import { monthLong } from "@/lib/plan";
import type { AccountReconcile, StatementCheck } from "@/lib/finance-types";
import { AlertTriangle, CheckCircle2, Clock, OctagonAlert, type LucideIcon } from "lucide-react";

const TONE_ICON: Record<string, { variant: "ok" | "warn" | "bad" | "neutral"; Icon: LucideIcon }> = {
  ok: { variant: "ok", Icon: CheckCircle2 },
  warn: { variant: "warn", Icon: AlertTriangle },
  bad: { variant: "bad", Icon: OctagonAlert },
  neutral: { variant: "neutral", Icon: Clock },
};

function StatusPill({ s }: { s: StatementCheck }) {
  const word = reconcileWord(s.accepted ? "balanced" : s.status, s.difference, amount);
  const { variant, Icon } = TONE_ICON[word.tone];
  return (
    <Badge variant={variant}>
      <Icon aria-hidden="true" />
      {word.label}
    </Badge>
  );
}

function titleOf(s: StatementCheck): string {
  const end = s.period_end ?? s.period_start;
  if (!end) return s.label ?? (s.source === "card_bill" ? "Card bill" : "Statement");
  return `${monthLong(end.slice(0, 7))} ${end.slice(0, 4)}`;
}

function subOf(s: StatementCheck): string {
  const range =
    s.period_start && s.period_end
      ? `${dayMonth(s.period_start)} to ${dayMonth(s.period_end)}`
      : s.period_end
        ? `Up to ${fullDate(s.period_end)}`
        : null;
  const kind = s.source === "card_bill" ? "Card bill" : (s.label ?? "Statement");
  return range ? `${kind}, ${range}` : kind;
}

function inFinpilot(s: StatementCheck): number | null {
  if (s.statement_total == null) return null;
  return s.difference ? s.statement_total - s.difference : s.statement_total;
}

/** The statements table: what each statement or bill says, what Finpilot holds, and the verdict with its reason. */
export function StatementsCard({ account }: { account: AccountReconcile | undefined }) {
  const noun = account?.kind === "card" ? "bill" : "statement";
  return (
    <Card>
      <CardHeading
        icon={ShieldCheck}
        title="Statements"
        description={account ? `Finpilot totals compared with each ${account.name} ${noun}` : undefined}
      />
      {!account || account.statements.length === 0 ? (
        <div className="px-(--card-spacing)">
          <EmptyState
            icon={ShieldCheck}
            title="Import a statement to check this account"
            description="Each statement is compared with what Finpilot holds, and the result shows here."
            action={
              <Button nativeButton={false} render={<Link href="/transactions?import=1" />} size="sm">
                Import a statement
              </Button>
            }
          />
        </div>
      ) : (
        <>
          <div className="hidden px-(--card-spacing) md:block">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Statement</TableHead>
                  <TableHead className="text-right">On statement</TableHead>
                  <TableHead className="text-right">In Finpilot</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>
                    <span className="sr-only">Action</span>
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {account.statements.map((s) => {
                  const mine = inFinpilot(s);
                  const open = !s.accepted && (s.status === "gap" || s.status === "mismatch");
                  return (
                    <TableRow key={s.id} className="min-h-[52px]">
                      <TableCell>
                        <div className="text-[14px] font-semibold">{titleOf(s)}</div>
                        <div className="type-meta text-muted-foreground">{subOf(s)}</div>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{s.statement_total == null ? "–" : amount(s.statement_total)}</TableCell>
                      <TableCell className="text-right tabular-nums">{mine == null ? "–" : amount(mine)}</TableCell>
                      <TableCell className="whitespace-normal">
                        <div className="flex flex-col items-start gap-1">
                          <StatusPill s={s} />
                          <span className="type-caption max-w-[30ch] text-muted-foreground">
                            {reconcileReason(s.status, s.source, s.difference, s.accepted, s.reason)}
                          </span>
                        </div>
                      </TableCell>
                      <TableCell className="whitespace-nowrap text-right">
                        {open && (
                          <Button variant="outline" size="sm" nativeButton={false} render={<Link href="/transactions" />}>
                            Find the gap
                          </Button>
                        )}
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          <ul className="flex flex-col px-(--card-spacing) md:hidden">
            {account.statements.map((s) => {
              const mine = inFinpilot(s);
              const open = !s.accepted && (s.status === "gap" || s.status === "mismatch");
              return (
                <li key={s.id} className="flex flex-col gap-1.5 border-t border-border/60 py-3 first:border-t-0">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[14px] font-semibold">{titleOf(s)}</span>
                    <StatusPill s={s} />
                  </div>
                  <span className="type-meta text-muted-foreground tabular-nums">
                    Statement {s.statement_total == null ? "–" : amount(s.statement_total)}, Finpilot {mine == null ? "–" : amount(mine)}
                  </span>
                  <span className="type-caption text-muted-foreground">
                    {reconcileReason(s.status, s.source, s.difference, s.accepted, s.reason)}
                  </span>
                  {open && (
                    <Button variant="outline" size="sm" className="w-fit" nativeButton={false} render={<Link href="/transactions" />}>
                      Find the gap
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </Card>
  );
}
