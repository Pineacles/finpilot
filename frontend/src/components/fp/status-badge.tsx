import { AlertTriangle, CheckCircle2, Clock, OctagonAlert, Repeat } from "lucide-react";
import { Badge } from "@/components/ui/badge";

// Status badges carry a word and an icon, never colour alone (DESIGN.md sections 1 and 13).

export type Status = "on-track" | "close" | "over" | "pending" | "transfer";

const STATUS = {
  "on-track": { variant: "ok", label: "On track", Icon: CheckCircle2 },
  close: { variant: "warn", label: "Close", Icon: AlertTriangle },
  over: { variant: "bad", label: "Over", Icon: OctagonAlert },
  pending: { variant: "pending", label: "Pending", Icon: Clock },
  transfer: { variant: "transfer", label: "Transfer", Icon: Repeat },
} as const;

/** Budget and transaction status: On track, Close, Over, Pending (dashed) and Transfer.
 *  `label` overrides the word (for example "Balanced" or "Gap"). */
export function StatusBadge({ status, label, className }: { status: Status; label?: string; className?: string }) {
  const { variant, label: word, Icon } = STATUS[status];
  return (
    <Badge variant={variant} className={className}>
      <Icon aria-hidden="true" />
      {label ?? word}
    </Badge>
  );
}
