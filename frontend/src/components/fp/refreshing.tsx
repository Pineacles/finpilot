import { cn } from "@/lib/utils";

/** Keeps a view that already has data on screen while a new period or filter loads: the content
 *  dims a little (after 120 ms, so fast loads never flicker) and a thin bar runs along the top.
 *  Use with `placeholderData: keepPreviousData` and pass `isPlaceholderData`/`isFetching`. */
export function Refreshing({ active, children, className }: { active: boolean; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("refreshing content-in relative", className)} data-active={active ? "" : undefined} aria-busy={active || undefined}>
      <span className="refreshing-bar" aria-hidden="true" />
      <div className="refreshing-content">{children}</div>
    </div>
  );
}
