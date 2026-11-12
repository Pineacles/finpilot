import { TrendingUp } from "lucide-react";
import { cn } from "@/lib/utils";

/** The FinPilot mark: iris tile, white trend line. Names are never translated. */
export function BrandMark({ size = 34, className }: { size?: number; className?: string }) {
  return (
    <span
      className={cn("flex shrink-0 items-center justify-center rounded-[11px] bg-primary text-primary-foreground shadow-[inset_0_1px_0_rgb(255_255_255/.28),0_8px_18px_-10px_var(--primary)]", className)}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <TrendingUp style={{ width: size * 0.5, height: size * 0.5 }} strokeWidth={2.4} />
    </span>
  );
}
