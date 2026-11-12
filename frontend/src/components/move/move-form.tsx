"use client";

import { useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDownUp, ArrowLeftRight, Landmark } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { EmptyState } from "@/components/fp/empty-state";
import { CardHeading } from "@/components/fp/card-heading";
import { ErrorState, LoadingBlock, useOnline } from "@/components/fp/states";
import { Field, selectClass } from "@/components/settings/fields";
import { invalidateMoney } from "@/hooks/use-screen-data";
import { amount as formatAmount, zurichDay } from "@/lib/format";
import { moveApi } from "@/lib/move-api";
import { destinations, movableAccounts, moveProblems, newIdempotencyKey, parseAmount, type MoveForm as Form } from "@/lib/move";
import { screensApi } from "@/lib/api";

/** Move money (DESIGN.md "Add or import"): between two of your own bank or cash accounts in the same
 *  currency. It never counts as spending. Success shows a toast with Undo, which deletes both legs. */
export function MoveForm() {
  const router = useRouter();
  const qc = useQueryClient();
  const online = useOnline();
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: screensApi.accounts });
  const [form, setForm] = useState<Form>(() => ({ from: "", to: "", amount: "", date: zurichDay(new Date()), notes: "" }));
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // One key per distinct request: a retry of the same form after a network error cannot move twice.
  const key = useRef(newIdempotencyKey());

  const list = useMemo(() => movableAccounts(accounts.data ?? []), [accounts.data]);
  const from = list.find((a) => a.id === form.from);
  const targets = useMemo(() => destinations(accounts.data ?? [], form.from), [accounts.data, form.from]);
  const to = targets.find((a) => a.id === form.to);
  const problems = moveProblems(form, accounts.data ?? []);
  const shown = touched ? problems : {};
  const value = parseAmount(form.amount);

  const edit = (patch: Partial<Form>) => {
    key.current = newIdempotencyKey();
    setError(null);
    setForm((f) => {
      const next = { ...f, ...patch };
      // Changing the source clears a destination it cannot reach (another currency).
      if ("from" in patch && !destinations(accounts.data ?? [], next.from).some((a) => a.id === next.to)) next.to = "";
      return next;
    });
  };
  const swap = () => edit({ from: form.to, to: form.from });

  const undo = useMutation({
    mutationFn: (id: string) => moveApi.undo(id),
    onSuccess: () => {
      invalidateMoney(qc);
      qc.invalidateQueries({ queryKey: ["accounts"] });
      toast.add({ title: "Move undone", type: "success", timeout: 4000 });
    },
    onError: () => toast.add({ title: "Could not undo the move", description: "Delete both entries from Activity.", type: "error" }),
  });

  const send = useMutation({
    mutationFn: () =>
      moveApi.create(
        { from_account_id: form.from, to_account_id: form.to, amount: value ?? 0, date: form.date, ...(form.notes.trim() ? { notes: form.notes.trim() } : {}) },
        key.current,
      ),
    onSuccess: (t) => {
      invalidateMoney(qc);
      qc.invalidateQueries({ queryKey: ["accounts"] });
      toast.add({
        title: `Moved ${formatAmount(value ?? 0)} ${from?.currency ?? ""}`.trim(),
        description: `${from?.name ?? "Account"} to ${to?.name ?? "account"}. Not counted as spending.`,
        type: "success",
        timeout: 8000,
        actionProps: { children: "Undo", onClick: () => undo.mutate(t.id) },
      });
      router.push("/accounts");
    },
    onError: (e) => setError(e instanceof Error ? e.message : "The money could not be moved."),
  });

  const submit = () => {
    setTouched(true);
    if (Object.keys(problems).length > 0) return;
    send.mutate();
  };

  if (accounts.isError) {
    return <ErrorState title="Accounts could not be loaded" message="Reload the page to try again." onRetry={() => void accounts.refetch()} />;
  }
  if (accounts.isPending) {
    return <LoadingBlock><Skeleton className="h-96 max-w-xl" /></LoadingBlock>;
  }
  if (list.length < 2) {
    return (
      <EmptyState
        icon={Landmark}
        title="You need two accounts to move money"
        description="Bank and cash accounts appear here once you have added or imported two of them."
        action={<Button nativeButton={false} render={<Link href="/import" />}>Import a statement</Button>}
      />
    );
  }

  return (
    <Card className="max-w-xl">
      <CardHeading icon={ArrowLeftRight} title="Move money" description="Between your own accounts. Never counted as spending." />
      <CardContent>
        <form onSubmit={(e) => { e.preventDefault(); submit(); }} className="flex flex-col gap-4" noValidate>
          <div className="flex flex-col gap-3 sm:grid sm:grid-cols-[1fr_auto_1fr] sm:items-start">
            <Field label="From" error={shown.from} hint={from ? `Holds ${formatAmount(from.balance)} ${from.currency}` : undefined}>
              {(p) => (
                <select {...p} className={selectClass} value={form.from} onChange={(e) => edit({ from: e.target.value })}>
                  <option value="">Choose an account</option>
                  {list.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              )}
            </Field>
            <Button type="button" variant="outline" size="icon" className="self-center sm:mt-7" aria-label="Swap the two accounts" onClick={swap} disabled={!form.from || !form.to}>
              <ArrowDownUp aria-hidden="true" />
            </Button>
            <Field label="To" error={shown.to} hint={to ? `Holds ${formatAmount(to.balance)} ${to.currency}` : from && targets.length === 0 ? `No other ${from.currency} account to move to.` : undefined}>
              {(p) => (
                <select {...p} className={selectClass} value={form.to} onChange={(e) => edit({ to: e.target.value })} disabled={!form.from}>
                  <option value="">Choose an account</option>
                  {targets.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              )}
            </Field>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={`Amount${from ? ` (${from.currency})` : ""}`} error={shown.amount}>
              {(p) => <Input {...p} inputMode="decimal" autoComplete="off" placeholder="0.00" value={form.amount} onChange={(e) => edit({ amount: e.target.value })} />}
            </Field>
            <Field label="Date" error={shown.date}>
              {(p) => <Input {...p} type="date" value={form.date} onChange={(e) => edit({ date: e.target.value })} />}
            </Field>
          </div>

          <Field label="Note (optional)" error={shown.notes}>
            {(p) => <Input {...p} maxLength={1000} placeholder="Rent buffer, cash for the trip..." value={form.notes} onChange={(e) => edit({ notes: e.target.value })} />}
          </Field>

          {error && <p role="alert" className="text-[13px] text-loss">{error}</p>}
          {!online && <p role="status" className="type-meta text-muted-foreground">You are offline. Moving money needs a connection.</p>}
          <p className="type-meta text-muted-foreground">
            Statements you import later may list this move too. If both show up, delete the one you added here.
          </p>
          <div className="flex gap-2">
            <Button type="submit" disabled={send.isPending || !online}>{send.isPending ? "Moving..." : "Move money"}</Button>
            <Button type="button" variant="outline" onClick={() => router.back()}>Cancel</Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
