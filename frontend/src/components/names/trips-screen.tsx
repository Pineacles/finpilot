"use client";

import { useMemo, useState } from "react";
import { Plane } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState } from "@/components/fp/states";
import { ActionSheet } from "@/components/names/action-sheet";
import { useTrip, useTripCandidates, useTripMutation, useTripPreview, useTrips } from "@/hooks/use-names";
import { amount, fullDate } from "@/lib/format";
import { addDays } from "@/lib/trips";
import { tripsApi, type TripCandidate, type TripSummary } from "@/lib/names-api";

/** Trips: runs of foreign payments Finpilot found, for the owner to confirm, and the confirmed trips. */
export function TripsScreen() {
  const candidates = useTripCandidates();
  const trips = useTrips();
  const [confirming, setConfirming] = useState<TripCandidate | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  return (
    <div className="flex flex-col gap-4">
      <p className="type-meta text-muted-foreground">
        A trip takes its payments out of your everyday budgets and averages. Nothing becomes a trip until you confirm it.
      </p>

      <Card>
        <CardHeading icon={Plane} title="Looks like a trip" />
        <CardContent className="flex flex-col gap-3">
          {candidates.isError ? <ErrorState title="Trips could not be searched" onRetry={() => candidates.refetch()} />
            : !candidates.data ? <Skeleton className="h-20 w-full" />
            : candidates.data.length === 0 ? <p className="type-meta text-muted-foreground">No new trips found.</p>
            : candidates.data.map((c) => (
              <div key={`${c.currency}${c.start_date}`} className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card p-3">
                <div className="flex min-w-0 flex-1 flex-col">
                  <span className="text-[14px] font-semibold">{c.country}, {c.currency}</span>
                  <span className="type-meta text-muted-foreground">{fullDate(c.start_date)} to {fullDate(c.end_date)}, {c.count} payments</span>
                </div>
                <span className="font-semibold tabular-nums">CHF {amount(c.total)}</span>
                <Button size="sm" onClick={() => setConfirming(c)}>Confirm trip</Button>
              </div>
            ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeading icon={Plane} title="Your trips" />
        <CardContent className="flex flex-col gap-3">
          {trips.isError ? <ErrorState title="Trips could not be loaded" onRetry={() => trips.refetch()} />
            : !trips.data ? <Skeleton className="h-20 w-full" />
            : trips.data.length === 0 ? <EmptyState icon={Plane} title="No trips yet" description="Confirm a trip above to keep it apart from everyday spending." />
            : trips.data.map((t) => <TripCard key={t.id} trip={t} onOpen={() => setOpen(t.id)} />)}
        </CardContent>
      </Card>

      <ConfirmSheet candidate={confirming} onClose={() => setConfirming(null)} />
      <DetailSheet id={open} onClose={() => setOpen(null)} />
    </div>
  );
}

function TripCard({ trip, onOpen }: { trip: TripSummary; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card p-3 text-left hover:bg-muted/60">
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="text-[14px] font-semibold">{trip.name}</span>
        <span className="type-meta text-muted-foreground">{fullDate(trip.start_date)} to {fullDate(trip.end_date)}, {trip.count} payments, CHF {amount(trip.per_day)} a day</span>
      </div>
      <span className="font-semibold tabular-nums">CHF {amount(trip.total)}</span>
    </button>
  );
}

function ConfirmSheet({ candidate, onClose }: { candidate: TripCandidate | null; onClose: () => void }) {
  return (
    <ActionSheet open={!!candidate} onOpenChange={(o) => { if (!o) onClose(); }} title="Confirm trip" description="Stretch the dates to catch flights and hotels billed in CHF, then pick what belongs.">
      {candidate && <ConfirmBody key={`${candidate.currency}${candidate.start_date}`} c={candidate} onClose={onClose} />}
    </ActionSheet>
  );
}

function ConfirmBody({ c, onClose }: { c: TripCandidate; onClose: () => void }) {
  const [name, setName] = useState(c.suggested_name);
  const [start, setStart] = useState(c.start_date);
  const [end, setEnd] = useState(c.end_date);
  const [counted, setCounted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const valid = start <= end;
  const preview = useTripPreview(start, end, c.currency, valid);
  // Core payments start ticked; anything else the owner ticks stays ticked while the dates move.
  const [extra, setExtra] = useState<ReadonlySet<string>>(new Set());
  const [off, setOff] = useState<ReadonlySet<string>>(new Set());
  const rows = useMemo(() => preview.data ?? [], [preview.data]);
  const chosen = rows.filter((r) => (r.core ? !off.has(r.id) : extra.has(r.id)));
  const create = useTripMutation((v: Parameters<typeof tripsApi.create>[0]) => tripsApi.create(v));

  const toggle = (id: string, core: boolean, on: boolean) => {
    const flip = (s: ReadonlySet<string>, add: boolean) => { const n = new Set(s); if (add) n.add(id); else n.delete(id); return n; };
    if (core) setOff((s) => flip(s, !on)); else setExtra((s) => flip(s, on));
  };
  const save = async () => {
    setError(null);
    try {
      const t = await create.mutateAsync({ name: name.trim(), start_date: start, end_date: end, transaction_ids: chosen.map((r) => r.id), count_in_averages: counted });
      toast.add({ title: `${t.name} confirmed, ${t.count} payments`, type: "success", timeout: 4000 });
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The trip could not be saved.");
    }
  };

  return (
    <div className="flex flex-col gap-4 pt-1">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="trip-name">Name</Label>
        <Input id="trip-name" value={name} onChange={(e) => setName(e.target.value)} className="bg-card text-base" maxLength={120} />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="trip-start">From</Label>
          <Input id="trip-start" type="date" value={start} max={end} onChange={(e) => setStart(e.target.value)} className="bg-card text-base" />
          <button type="button" className="type-meta self-start text-primary" onClick={() => setStart(addDays(start, -3))}>3 days earlier</button>
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="trip-end">To</Label>
          <Input id="trip-end" type="date" value={end} min={start} onChange={(e) => setEnd(e.target.value)} className="bg-card text-base" />
          <button type="button" className="type-meta self-start text-primary" onClick={() => setEnd(addDays(end, 3))}>3 days later</button>
        </div>
      </div>
      {!valid && <p role="alert" className="text-[13px] text-destructive">The trip ends before it starts.</p>}
      {preview.isLoading ? <Skeleton className="h-24 w-full" /> : (
        <ul className="flex max-h-[40vh] flex-col divide-y divide-border/60 overflow-y-auto rounded-lg border border-border bg-card" aria-label="Payments in these dates">
          {rows.map((r) => {
            const on = r.core ? !off.has(r.id) : extra.has(r.id);
            return (
              <li key={r.id} className="flex items-start gap-2 px-3 py-2">
                <Checkbox id={`tp-${r.id}`} checked={on} onCheckedChange={(v) => toggle(r.id, r.core, v === true)} />
                <Label htmlFor={`tp-${r.id}`} className="flex min-w-0 flex-1 items-baseline justify-between gap-2 font-normal">
                  <span className="flex min-w-0 flex-col"><span className="truncate text-[13.5px]" translate="no">{r.merchant}</span><span className="type-meta text-muted-foreground">{fullDate(r.date)}{r.core ? "" : ", not in " + c.currency}</span></span>
                  <span className="tabular-nums">{amount(r.amount)}</span>
                </Label>
              </li>
            );
          })}
        </ul>
      )}
      <div className="flex items-center gap-2">
        <Checkbox id="trip-count" checked={counted} onCheckedChange={(v) => setCounted(v === true)} />
        <Label htmlFor="trip-count" className="type-meta font-medium">Count this trip in my budgets and averages anyway</Label>
      </div>
      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button onClick={save} disabled={!valid || !name.trim() || chosen.length === 0 || create.isPending}>
          {create.isPending && <Spinner aria-hidden="true" />}
          Confirm {chosen.length} payments
        </Button>
      </div>
    </div>
  );
}

function DetailSheet({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useTrip(id);
  const update = useTripMutation((v: { id: string; counted: boolean }) => tripsApi.update(v.id, { count_in_averages: v.counted }));
  const change = useTripMutation((v: { id: string; remove: string }) => tripsApi.change(v.id, { remove: [v.remove] }));
  const del = useTripMutation((tripId: string) => tripsApi.remove(tripId));
  const t = q.data;
  return (
    <ActionSheet open={!!id} onOpenChange={(o) => { if (!o) onClose(); }} title={t?.name ?? "Trip"} description={t ? `${fullDate(t.start_date)} to ${fullDate(t.end_date)}` : undefined}>
      {!t ? <Skeleton className="h-32 w-full" /> : (
        <div className="flex flex-col gap-4 pt-1">
          <div className="grid grid-cols-3 gap-2 text-center">
            <Stat label="Total" value={`CHF ${amount(t.total)}`} />
            <Stat label="Per day" value={`CHF ${amount(t.per_day)}`} />
            <Stat label="Payments" value={String(t.count)} />
          </div>
          <section aria-label="Top categories" className="flex flex-col gap-1">
            <h3 className="text-[13px] font-[650]">Where it went</h3>
            {t.top_categories.map((c) => <div key={c.name} className="flex justify-between text-[13.5px]"><span>{c.name}</span><span className="tabular-nums">{amount(c.total)}</span></div>)}
          </section>
          <div className="flex items-center gap-2">
            <Checkbox id="trip-detail-count" checked={t.count_in_averages} onCheckedChange={(v) => update.mutate({ id: t.id, counted: v === true })} />
            <Label htmlFor="trip-detail-count" className="type-meta font-medium">Count in my budgets and averages</Label>
          </div>
          <ul className="flex max-h-[34vh] flex-col divide-y divide-border/60 overflow-y-auto rounded-lg border border-border bg-card">
            {t.transactions.map((x) => (
              <li key={x.id} className="flex items-center gap-2 px-3 py-2 text-[13.5px]">
                <span className="flex min-w-0 flex-1 flex-col"><span className="truncate" translate="no">{x.merchant}</span><span className="type-meta text-muted-foreground">{fullDate(x.date)}</span></span>
                <span className="tabular-nums">{amount(x.amount)}</span>
                <Button size="sm" variant="ghost" onClick={() => change.mutate({ id: t.id, remove: x.id })} aria-label={`Take ${x.merchant} out of the trip`}>Remove</Button>
              </li>
            ))}
          </ul>
          <Button variant="destructive" disabled={del.isPending} onClick={() => del.mutate(t.id, { onSuccess: (r) => { toast.add({ title: `Trip removed, ${r.released} payments back in your everyday figures`, type: "success", timeout: 4000 }); onClose(); } })}>
            Remove trip
          </Button>
        </div>
      )}
    </ActionSheet>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="flex flex-col rounded-lg bg-muted p-2"><span className="type-meta text-muted-foreground">{label}</span><span className="text-[14px] font-semibold tabular-nums">{value}</span></div>;
}
