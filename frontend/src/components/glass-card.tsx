import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

interface GlassCardProps {
  children: React.ReactNode;
  className?: string;
  /** Ignored. Kept so screens that still pass it compile; cards no longer animate in one by one. */
  delay?: number;
}

/** Legacy wrapper for the screens that are not redesigned yet. New code uses Card directly. */
export function GlassCard({ children, className }: GlassCardProps) {
  return <Card className={cn("block p-[22px]", className)}>{children}</Card>;
}
