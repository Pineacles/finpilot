import type { LucideIcon } from "lucide-react";
import { CardAction, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

// Card header with the 30px icon chip. `kind` colours the chip by what the card is about (net worth
// green, investments orange, cards red, banks cobalt, budgets amber, bills teal); without it the chip
// stays neutral. Data identity (a category, a holding) still rides on the dot (ToneDot).

export type Kind = "worth" | "invest" | "card" | "bank" | "budget" | "bills";

export function IconChip({ icon: Icon, kind, className }: { icon: LucideIcon; kind?: Kind; className?: string }) {
  return (
    <span className={cn("tone-chip size-[30px] shrink-0 rounded-[9px]", className)} data-kind={kind} aria-hidden="true">
      <Icon className="size-4" />
    </span>
  );
}

export interface CardHeadingProps {
  icon: LucideIcon;
  /** What the card is about; colours the icon chip. */
  kind?: Kind;
  title: React.ReactNode;
  description?: React.ReactNode;
  /** Right-aligned content: a ChangePill, a LivePill, a link or a menu button. */
  action?: React.ReactNode;
  /** Heading level of the title for the document outline. Default h2. */
  as?: "h2" | "h3";
  className?: string;
}

export function CardHeading({ icon, kind, title, description, action, as: As = "h2", className }: CardHeadingProps) {
  return (
    <CardHeader className={cn("items-center", className)}>
      <div className="flex min-w-0 items-center gap-2.5">
        <IconChip icon={icon} kind={kind} />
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
