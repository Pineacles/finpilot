"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCheck } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Card, CardContent } from "@/components/ui/card";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { ReviewCard, type DecisionResult } from "@/components/review/review-card";
import { Info } from "lucide-react";
import { useOverviewQuery } from "@/hooks/queries";
import { invalidateMoney, useReviewQuery } from "@/hooks/use-screen-data";
import { describeReview, reviewCount, reviewSubtitle, type ReviewActionId } from "@/lib/review";
import type { ReviewItem } from "@/lib/types";

const KEYS: { key: string; label: string }[] = [
  { key: "A", label: "Accept or match" },
  { key: "D", label: "Dismiss" },
  { key: "J", label: "Next item" },
  { key: "K", label: "Previous item" },
];

function typing(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
}

export default function ReviewPage() {
  const qc = useQueryClient();
  const queue = useReviewQuery();
  const overview = useOverviewQuery();
  const accounts = useMemo(() => overview.data?.accounts ?? [], [overview.data]);
  const accountMap = useMemo(() => new Map(accounts.map((a) => [a.id, a.name])), [accounts]);
  const [decided, setDecided] = useState<ReadonlySet<string>>(new Set());
  const [activeId, setActiveId] = useState<string | null>(null);
  const runners = useRef(new Map<string, (a: ReviewActionId) => void>());

  const all = queue.data?.items;
  const open = useMemo(() => (all ?? []).filter((i) => i.kind !== "deleted_transaction"), [all]);
  const deleted = useMemo(() => (all ?? []).filter((i) => i.kind === "deleted_transaction"), [all]);
  const count = reviewCount(queue.data?.counts) - [...decided].filter((id) => open.some((i) => i.id === id)).length;

  const registerRunner = useCallback((id: string, run: ((a: ReviewActionId) => void) | null) => {
    if (run) runners.current.set(id, run);
    else runners.current.delete(id);
  }, []);

  const onDecided = useCallback(
    (item: ReviewItem, result: DecisionResult) => {
      setDecided((s) => new Set(s).add(item.id));
      toast.add({
        title: result.message,
        timeout: 6000,
        ...(result.undo ? { actionProps: { children: "Undo", onClick: () => void result.undo?.().then(() => invalidateMoney(qc)) } } : {}),
      });
      // Let the card collapse (200ms) before the list refetches.
      setTimeout(() => {
        invalidateMoney(qc);
        setDecided((s) => { const n = new Set(s); n.delete(item.id); return n; });
      }, 220);
    },
    [qc],
  );

  const visibleOpen = useMemo(() => open.filter((i) => !decided.has(i.id)), [open, decided]);

  // Keyboard on desktop: J next, K previous, A accepts the suggested decision, D dismisses.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
      const k = e.key.toLowerCase();
      if (!["a", "d", "j", "k"].includes(k) || visibleOpen.length === 0) return;
      const idx = Math.max(0, visibleOpen.findIndex((i) => i.id === activeId));
      if (k === "j" || k === "k") {
        const next = visibleOpen[Math.min(visibleOpen.length - 1, Math.max(0, idx + (k === "j" ? 1 : -1)))];
        if (!next) return;
        setActiveId(next.id);
        document.querySelector<HTMLElement>(`[data-review-id="${CSS.escape(next.id)}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
        return;
      }
      const item = visibleOpen[idx];
      if (!item) return;
      const actions = describeReview(item).actions;
      const target = k === "a" ? actions.find((a) => a.id !== "dismiss") : actions.find((a) => a.id === "dismiss");
      if (target) { e.preventDefault(); runners.current.get(item.id)?.(target.id); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [visibleOpen, activeId]);

  const active = activeId ?? visibleOpen[0]?.id ?? null;
  const render = (list: ReviewItem[]) =>
    list.map((i) => (
      <ReviewCard
        key={i.id}
        item={i}
        accounts={accountMap}
        accountOptions={accounts.map((a) => ({ id: a.id, name: a.name }))}
        active={active === i.id}
        collapsed={decided.has(i.id)}
        onDecided={onDecided}
        onFocus={() => setActiveId(i.id)}
        registerRunner={registerRunner}
      />
    ));

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-6">
      <div className="flex min-w-0 flex-col">
        <p className="mb-4 type-meta text-muted-foreground" aria-live="polite">{queue.data ? reviewSubtitle(Math.max(0, count)) : " "}</p>

        {queue.isError && <ErrorState className="mb-4" title="Review could not be loaded" message="Check your connection and try again." onRetry={() => queue.refetch()} />}

        {queue.isLoading ? (
          <LoadingBlock className="min-h-[360px]">
            <div className="flex flex-col gap-4">
              {[0, 1, 2].map((i) => <Skeleton key={i} className="h-44 rounded-[20px]" />)}
            </div>
          </LoadingBlock>
        ) : queue.data && visibleOpen.length === 0 && deleted.length === 0 ? (
          <EmptyState icon={CheckCheck} title="Nothing to review. New questions show up here." description="Finpilot asks when it is unsure about a merchant, a match or a mail it could not read." />
        ) : (
          <>
            {render(open)}
            {visibleOpen.length === 0 && (
              <EmptyState className="mb-4" icon={CheckCheck} title="Nothing is waiting for a decision." />
            )}
            {deleted.length > 0 && (
              <section aria-labelledby="deleted-h" className="mt-2">
                <h2 id="deleted-h" className="mb-3 px-1 text-[13px] font-[650]">Recently deleted</h2>
                {render(deleted)}
              </section>
            )}
          </>
        )}
      </div>

      <aside className="hidden min-w-0 flex-col gap-4 lg:flex" aria-label="How review works">
        <Card>
          <CardHeading icon={Info} title="How review works" />
          <CardContent className="flex flex-col gap-4">
            <p className="type-meta text-muted-foreground">
              Items land here when Finpilot is not sure: a possible duplicate or match, a statement that does not add up,
              or a mail it could not read. Nothing here counts toward budgets until you decide.
            </p>
            <div>
              <h3 className="mb-1 text-[13px] font-[650]">Keyboard</h3>
              <dl className="m-0 flex flex-col">
                {KEYS.map((k) => (
                  <div key={k.key} className="flex items-center justify-between border-b border-border py-2 last:border-0">
                    <dt className="type-meta text-muted-foreground">{k.label}</dt>
                    <dd className="m-0"><kbd className="inline-flex size-[22px] items-center justify-center rounded-md border border-border bg-card text-[11.5px] font-semibold">{k.key}</kbd></dd>
                  </div>
                ))}
              </dl>
            </div>
          </CardContent>
        </Card>
      </aside>
    </div>
  );
}
