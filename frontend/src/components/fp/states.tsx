"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { AlertCircle, CloudOff, Clock } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

// Loading, empty, error and offline states (DESIGN.md section 12).

// A route's loading.tsx skeleton and the page's own skeleton are two components with the same shape.
// When one replaces the other, the second must not fade in again from nothing: it takes over as is.
let visibleBlocks = 0;
let lastGone = 0;

/** Skeleton blocks in the final layout. They take their space at once (so nothing jumps when the
 *  data arrives) but fade in only after `delay` ms, so fast loads never flash. Screen readers always
 *  get "Loading…". Pass the real layout built from <Skeleton> as children; `className` lays them out
 *  (the children sit directly in that grid or flex box). */
export function LoadingBlock({
  children,
  delay = 200,
  label = "Loading…",
  className,
}: {
  children: React.ReactNode;
  delay?: number;
  label?: string;
  className?: string;
}) {
  // True when another skeleton is on screen (or left this instant): continue it without a new fade.
  const [takeover] = useState(() => typeof window !== "undefined" && (visibleBlocks > 0 || Date.now() - lastGone < 250));
  useEffect(() => {
    visibleBlocks++;
    return () => {
      visibleBlocks--;
      lastGone = Date.now();
    };
  }, []);
  return (
    <div role="status" aria-busy="true" className={cn(!takeover && "skeleton-reveal", className)} style={{ ["--reveal-delay" as string]: `${Math.max(0, delay)}ms` }}>
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="contents">{children}</div>
    </div>
  );
}

export interface ErrorStateProps {
  /** What failed: "Prices could not be refreshed". */
  title: string;
  /** What is shown instead and what to do: "Showing prices from 13:02." */
  message?: string;
  onRetry?: () => void;
  className?: string;
}

/** Sits next to the data it affects; last good values stay on screen. */
export function ErrorState({ title, message, onRetry, className }: ErrorStateProps) {
  return (
    <Alert variant="destructive" className={className}>
      <AlertCircle aria-hidden="true" />
      <AlertTitle>{title}</AlertTitle>
      {message && <AlertDescription>{message}</AlertDescription>}
      {onRetry && (
        <div className="col-start-2 mt-2">
          <Button variant="outline" size="sm" onClick={onRetry}>
            Try again
          </Button>
        </div>
      )}
    </Alert>
  );
}

function subscribeOnline(cb: () => void) {
  window.addEventListener("online", cb);
  window.addEventListener("offline", cb);
  return () => {
    window.removeEventListener("online", cb);
    window.removeEventListener("offline", cb);
  };
}

/** navigator.onLine as state. Server and first client render say online. */
export function useOnline(): boolean {
  return useSyncExternalStore(subscribeOnline, () => navigator.onLine, () => true);
}

/** Solid foreground-on-background bar under the status bar while offline. `lastSync` is a time
 *  like "14:32" (use format.time). Renders nothing while online. */
export function OfflineBar({ lastSync, className }: { lastSync?: string; className?: string }) {
  const online = useOnline();
  if (online) return null;
  return (
    <div role="status" className={cn("flex items-center justify-center gap-2 bg-foreground px-4 py-2 text-center type-meta text-background", className)}>
      <CloudOff className="size-4 shrink-0" aria-hidden="true" />
      {lastSync ? `Offline. Showing data from ${lastSync}.` : "Offline."}
    </div>
  );
}

export interface PendingChange {
  id: string;
  label: string;
}

/** Visible "Waiting to sync" list with a count. Changes made offline appear here and sync
 *  automatically when online (the owner of the queue shows a toast when done). */
export function WaitingToSync({ items, className }: { items: ReadonlyArray<PendingChange>; className?: string }) {
  if (items.length === 0) return null;
  return (
    <section aria-label="Waiting to sync" className={cn("surface-pending flex flex-col gap-2 p-4", className)}>
      <h2 className="flex items-center gap-2 text-[13px] font-semibold">
        <Clock className="size-4 text-muted-foreground" aria-hidden="true" />
        Waiting to sync
        <span className="text-muted-foreground tabular-nums">{items.length}</span>
      </h2>
      <ul className="flex flex-col gap-1 type-meta text-muted-foreground">
        {items.map((i) => (
          <li key={i.id}>{i.label}</li>
        ))}
      </ul>
    </section>
  );
}
