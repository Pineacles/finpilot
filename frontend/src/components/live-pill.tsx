import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

interface LivePillProps {
  className?: string;
  /** false = polling is paused (tab hidden) or the prices are stale: grey dot, no pulse. */
  live?: boolean;
  /** When stale, the time of the last good prices ("13:02"). Shown as "Prices from 13:02". */
  since?: string;
}

/** Neutral pill with a gain dot while fresh; a grey dot and "Prices from 13:02" when stale.
 *  Never keeps saying "Live" once refreshing has stopped. */
export function LivePill({ className, live = true, since }: LivePillProps) {
  if (!live) {
    return (
      <Badge variant="stale" role="status" className={cn(className)} title="Not refreshing">
        <span className="live-dot" data-stale="true" aria-hidden="true" />
        {since ? `Prices from ${since}` : "Paused"}
      </Badge>
    );
  }
  return (
    <Badge variant="live" role="status" className={cn(className)}>
      <span className="live-dot" aria-hidden="true" />
      Live
    </Badge>
  );
}
