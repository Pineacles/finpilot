import { Skeleton } from "@/components/ui/skeleton";
import { SkeletonRows } from "@/components/fp/empty-state";
import { LoadingBlock } from "@/components/fp/states";
import { cn } from "@/lib/utils";

// Loading shapes per screen, used both by the route's loading.tsx (shown the moment a link is
// tapped) and by the screen while its data loads, so the two hand over without a jump.

/** A card outline with a heading line and a body: the real card's frame, empty. */
export function CardSkeleton({ className, rows = 0, figure = false, chart = false }: { className?: string; rows?: number; figure?: boolean; chart?: boolean }) {
  return (
    <div className={cn("surface flex flex-col gap-4 rounded-xl p-4 md:p-[22px]", className)}>
      <div className="flex items-center gap-2.5">
        <Skeleton className="size-[30px] rounded-[9px]" />
        <Skeleton className="h-3.5 w-28" />
      </div>
      {figure && <Skeleton className="h-10 w-48 max-w-full rounded-lg" />}
      {chart && <Skeleton className="min-h-[120px] w-full flex-1 rounded-lg" />}
      {rows > 0 && <SkeletonRows count={rows} />}
    </div>
  );
}

export function OverviewSkeleton() {
  return (
    <LoadingBlock className="grid grid-cols-1 gap-4 md:grid-cols-8 lg:grid-cols-12">
      <CardSkeleton className="h-[300px] md:col-span-8" figure chart />
      <CardSkeleton className="h-[300px] md:col-span-4" figure rows={2} />
      <CardSkeleton className="h-[320px] md:col-span-8" rows={4} />
      <CardSkeleton className="h-[320px] md:col-span-4" rows={3} />
    </LoadingBlock>
  );
}

export function ActivitySkeleton() {
  return (
    <LoadingBlock className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_320px] lg:gap-6">
      <div className="flex min-w-0 flex-col gap-5">
        <Skeleton className="h-10 w-full rounded-lg" />
        <div className="flex gap-2">
          {[48, 84, 92, 84, 104].map((w, i) => <Skeleton key={i} className="h-10 rounded-full md:h-8" style={{ width: w }} />)}
        </div>
        <div className="surface rounded-[18px] p-3"><SkeletonRows count={7} /></div>
      </div>
      <div className="hidden flex-col gap-4 lg:flex">
        <CardSkeleton className="h-[240px]" figure rows={1} />
        <CardSkeleton className="h-[140px]" />
      </div>
    </LoadingBlock>
  );
}

export function PortfolioSkeleton() {
  return (
    <LoadingBlock className="flex flex-col gap-4">
      <div className="flex justify-end gap-2"><Skeleton className="h-9 w-40 rounded-full" /><Skeleton className="h-9 w-28 rounded-lg" /></div>
      <div className="grid gap-4 lg:grid-cols-12">
        <CardSkeleton className="h-[380px] lg:col-span-7" figure chart />
        <CardSkeleton className="h-[640px] max-lg:hidden lg:col-span-5 lg:row-span-2" figure chart />
        <CardSkeleton className="h-[300px] lg:col-span-7" rows={3} />
      </div>
    </LoadingBlock>
  );
}

function PlanTabsSkeleton() {
  return <Skeleton className="mb-4 h-10 w-full rounded-lg md:hidden" />;
}

export function PlanSkeleton() {
  return (
    <LoadingBlock>
      <PlanTabsSkeleton />
      <div className="grid gap-4 lg:grid-cols-12 lg:items-start">
        <CardSkeleton className="h-[460px] lg:col-span-8" rows={5} />
        <CardSkeleton className="h-[300px] lg:col-span-4" rows={3} />
      </div>
    </LoadingBlock>
  );
}

export function StatsSkeleton({ withTabs = true }: { withTabs?: boolean }) {
  return (
    <LoadingBlock>
      {withTabs && <PlanTabsSkeleton />}
      <div className="flex flex-col gap-4">
        {withTabs && <div className="flex items-center justify-between gap-3"><Skeleton className="h-3.5 w-64 max-w-[60%]" /><Skeleton className="h-9 w-56 rounded-lg" /></div>}
        <div className="grid gap-4 lg:grid-cols-2">
          <CardSkeleton className="h-[420px]" rows={5} />
          <CardSkeleton className="h-[420px]" chart />
          <CardSkeleton className="h-[360px] lg:col-span-2" chart />
        </div>
      </div>
    </LoadingBlock>
  );
}

export function AccountsSkeleton() {
  return (
    <LoadingBlock className="grid gap-4 md:grid-cols-12">
      <CardSkeleton className="h-72 md:col-span-5" rows={3} />
      <CardSkeleton className="h-96 max-md:hidden md:col-span-7" figure rows={4} />
    </LoadingBlock>
  );
}

export function SettingsSkeleton() {
  return (
    <LoadingBlock className="grid gap-4 lg:grid-cols-[200px_minmax(0,720px)] lg:gap-8">
      <div className="hidden flex-col gap-2 lg:flex">{[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-8 w-full rounded-lg" />)}</div>
      <div className="flex flex-col gap-4">
        <CardSkeleton className="h-[260px]" rows={2} />
        <CardSkeleton className="h-[220px]" rows={2} />
      </div>
    </LoadingBlock>
  );
}

export function ListSkeleton() {
  return (
    <LoadingBlock className="flex flex-col gap-4">
      <CardSkeleton rows={6} />
    </LoadingBlock>
  );
}
