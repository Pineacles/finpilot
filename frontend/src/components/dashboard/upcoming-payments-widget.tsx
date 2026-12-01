"use client";

import { useMemo, useState } from "react";
import { CalendarClock, Check, Sparkles, Trash2, X } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState, SkeletonRows } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { amount, dayDiff, dayMonth } from "@/lib/format";
import {
  useRecurringQuery, useRecurringDetectedQuery, useSettingsQuery, useUpdateSettings,
  useCreateRecurring, useDeleteRecurring,
} from "@/hooks/queries";
import { useMonthSummaryQuery } from "@/hooks/use-screen-data";

const WINDOW_DAYS = 30;
const SETTINGS_KEY = "dismissed_recurring_suggestions";
const monthShort = new Intl.DateTimeFormat("en-CH", { month: "short", timeZone: "Europe/Zurich" });

const normalizeMerchant = (name: string) => name.trim().toLowerCase();
const withinWindow = (iso: string) => dayDiff(new Date(), iso) <= WINDOW_DAYS;

interface UpcomingItem {
  key: string;
  name: string;
  amount: number;
  currency: string;
  frequency: string;
  next_due_date: string;
  suggested: boolean;
  recurringId?: string;
}

/** Bills due in the next 30 days: tracked recurring expenses and suggestions found in the history.
 *  Suggestions can be accepted (tracked from then on) or dismissed (remembered in the settings). */
export function UpcomingPaymentsWidget() {
  const recurringQuery = useRecurringQuery();
  const detectedQuery = useRecurringDetectedQuery();
  const settingsQuery = useSettingsQuery();
  const month = useMonthSummaryQuery();
  const updateSettings = useUpdateSettings();
  const createRecurring = useCreateRecurring();
  const deleteRecurring = useDeleteRecurring();

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<UpcomingItem | null>(null);
  const [error, setError] = useState<string | null>(null);

  const dismissed: string[] = useMemo(() => {
    const raw = settingsQuery.data?.settings?.[SETTINGS_KEY];
    if (!raw) return [];
    try {
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }, [settingsQuery.data]);

  const items: UpcomingItem[] = useMemo(() => {
    const tracked: UpcomingItem[] = (recurringQuery.data ?? [])
      .filter((r) => r.active && withinWindow(r.next_due_date))
      .map((r) => ({ key: `tracked:${r.id}`, name: r.name, amount: r.amount, currency: r.currency, frequency: r.frequency, next_due_date: r.next_due_date, suggested: false, recurringId: r.id }));
    const trackedMerchants = new Set((recurringQuery.data ?? []).map((r) => normalizeMerchant(r.name)));
    const suggested: UpcomingItem[] = (detectedQuery.data ?? [])
      .filter((s) => withinWindow(s.next_due_date))
      .filter((s) => !dismissed.includes(normalizeMerchant(s.merchant)))
      .filter((s) => !trackedMerchants.has(normalizeMerchant(s.merchant)))
      .map((s) => ({ key: `suggested:${normalizeMerchant(s.merchant)}`, name: s.merchant, amount: s.amount, currency: s.currency, frequency: s.frequency, next_due_date: s.next_due_date, suggested: true }));
    return [...tracked, ...suggested].sort((a, b) => a.next_due_date.localeCompare(b.next_due_date));
  }, [recurringQuery.data, detectedQuery.data, dismissed]);

  const act = async (item: UpcomingItem, fn: () => Promise<unknown>) => {
    setBusyKey(item.key);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : "That did not work. Try again.");
    } finally {
      setBusyKey(null);
    }
  };
  const accept = (item: UpcomingItem) =>
    act(item, () => createRecurring.mutateAsync({ name: item.name, amount: item.amount, currency: item.currency, frequency: item.frequency, next_due_date: item.next_due_date }));
  const dismiss = (item: UpcomingItem) =>
    act(item, () => updateSettings.mutateAsync({ [SETTINGS_KEY]: JSON.stringify(Array.from(new Set([...dismissed, normalizeMerchant(item.name)]))) }));
  const removeTracked = (item: UpcomingItem) => (item.recurringId ? act(item, () => deleteRecurring.mutateAsync(item.recurringId as string)) : Promise.resolve());

  const loading = recurringQuery.isLoading || detectedQuery.isLoading;
  const failed = recurringQuery.isError;
  const beforePayday = month.data?.still_due?.total;

  return (
    <Card className="h-full">
      <CardHeading
        icon={CalendarClock}
        kind="bills"
        title="Upcoming"
        action={beforePayday ? <span className="type-meta text-muted-foreground">{amount(beforePayday)} before payday</span> : undefined}
      />
      <CardContent>
        {failed ? (
          <ErrorState title="Upcoming payments could not be loaded" onRetry={() => recurringQuery.refetch()} />
        ) : loading ? (
          <LoadingBlock><SkeletonRows count={3} /></LoadingBlock>
        ) : items.length === 0 ? (
          <EmptyState icon={CalendarClock} title={`Nothing due in the next ${WINDOW_DAYS} days.`} className="border-0 p-2" />
        ) : (
          <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
            {items.slice(0, 5).map((item) => {
              const busy = busyKey === item.key;
              return (
                <li key={item.key} className="flex min-h-[52px] items-center gap-3 py-2">
                  <span className="tone-chip size-10 shrink-0 flex-col leading-none" aria-hidden="true">
                    <span className="text-[14px] font-bold text-foreground">{dayMonth(item.next_due_date).slice(0, 2)}</span>
                    <span className="mt-0.5 text-[10px] font-semibold uppercase">{monthShort.format(new Date(`${item.next_due_date}T12:00:00Z`))}</span>
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate text-[14px] font-semibold leading-tight" translate="no">{item.name}</span>
                    <span className="flex min-w-0 items-center gap-1.5 type-meta text-muted-foreground">
                      {item.suggested && <Badge variant="transfer" className="h-5 shrink-0"><Sparkles aria-hidden="true" />Suggested</Badge>}
                      <span className="truncate"><span className="capitalize">{item.frequency}</span>, due {dayMonth(item.next_due_date)}</span>
                    </span>
                  </span>
                  <Money value={item.amount} size="row" />
                  {item.suggested ? (
                    <span className="flex shrink-0 items-center">
                      <Button variant="ghost" size="icon" onClick={() => void accept(item)} disabled={busy} aria-label={`Track ${item.name} as a recurring expense`}>
                        {busy ? <Spinner aria-hidden="true" /> : <Check className="text-gain" aria-hidden="true" />}
                      </Button>
                      <Button variant="ghost" size="icon" onClick={() => void dismiss(item)} disabled={busy} aria-label={`Do not suggest ${item.name} again`}>
                        <X aria-hidden="true" />
                      </Button>
                    </span>
                  ) : (
                    <Button variant="ghost" size="icon" onClick={() => setConfirming(item)} disabled={busy} aria-label={`Stop tracking ${item.name}`}>
                      {busy ? <Spinner aria-hidden="true" /> : <Trash2 aria-hidden="true" />}
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {error && <p role="alert" className="mt-2 text-[13px] text-destructive">{error}</p>}
      </CardContent>

      <AlertDialog open={confirming !== null} onOpenChange={(o) => { if (!o) setConfirming(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Stop tracking {confirming?.name}?</AlertDialogTitle>
            <AlertDialogDescription>It leaves the upcoming list and the money still due before payday. Past transactions stay.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep tracking</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => { const i = confirming; setConfirming(null); if (i) void removeTracked(i); }}>Stop tracking</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Card>
  );
}
