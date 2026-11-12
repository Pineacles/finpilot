import type { LucideIcon } from "lucide-react";
import { CardAction, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

// Card header with the neutral 30px icon chip (muted fill, muted icon). Identity colour never
// goes on a chip; the dot (ToneDot) carries it.

export function IconChip({ icon: Icon, className }: { icon: LucideIcon; className?: string }) {
  return (
    <span className={cn("tone-chip size-[30px] shrink-0 rounded-[9px]", className)} aria-hidden="true">
      <Icon className="size-4" />
    </span>
  );
}

export interface CardHeadingProps {
  icon: LucideIcon;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Right-aligned content: a ChangePill, a LivePill, a link or a menu button. */
  action?: React.ReactNode;
  /** Heading level of the title for the document outline. Default h2. */
  as?: "h2" | "h3";
  className?: string;
}

export function CardHeading({ icon, title, description, action, as: As = "h2", className }: CardHeadingProps) {
  return (
    <CardHeader className={cn("items-center", className)}>
      <div className="flex min-w-0 items-center gap-2.5">
        <IconChip icon={icon} />
        <CardTitle className="truncate">
          <As>{title}</As>
        </CardTitle>
      </div>
      {description && <CardDescription className="col-span-full type-meta">{description}</CardDescription>}
      {action && <CardAction className="self-center">{action}</CardAction>}
    </CardHeader>
  );
}

/** 8px identity dot before a category; add `holding` for the 10px corner dot on a holding chip. */
export function ToneDot({ tone, className }: { tone: string; className?: string }) {
  return <span className={cn("tone-dot", className)} data-tone={tone} aria-hidden="true" />;
}
