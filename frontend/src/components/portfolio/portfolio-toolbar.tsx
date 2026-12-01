"use client";

import { Plus, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ShareToggle } from "@/components/portfolio/share-toggle";
import { cn } from "@/lib/utils";

/** "Updated 14:32": neutral pill with a gain dot while the prices refresh, a grey dot when they do not. */
export function UpdatedPill({ at, live }: { at: string | null; live: boolean }) {
  return (
    <Badge variant={live ? "live" : "stale"} role="status" className="h-7 px-2.5 max-md:hidden">
      <span className="live-dot" data-stale={live ? undefined : "true"} aria-hidden="true" />
      {at ? (live ? `Updated ${at}` : `Prices from ${at}`) : "Loading prices"}
    </Badge>
  );
}

export function PortfolioToolbar({
  updatedAt,
  live,
  refreshing,
  onRefresh,
  onAdd,
}: {
  updatedAt: string | null;
  live: boolean;
  refreshing: boolean;
  onRefresh: () => void;
  onAdd: () => void;
}) {
  return (
    <div className="flex items-center justify-end gap-2">
      <ShareToggle />
      <UpdatedPill at={updatedAt} live={live} />
      <Button variant="outline" size="icon" aria-label="Refresh prices" onClick={onRefresh} disabled={refreshing}>
        <RefreshCw className={cn(refreshing && "animate-spin motion-reduce:animate-none")} aria-hidden="true" />
      </Button>
      <Button onClick={onAdd} aria-label="Add trade">
        <Plus data-icon="inline-start" aria-hidden="true" />
        <span className="max-md:sr-only">Add trade</span>
      </Button>
    </div>
  );
}
