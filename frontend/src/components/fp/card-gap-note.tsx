"use client";

import { useQuery } from "@tanstack/react-query";
import { Info } from "lucide-react";
import { screensApi } from "@/lib/api";
import { cardGapNote } from "@/lib/card-gap";
import { amount } from "@/lib/format";
import { cn } from "@/lib/utils";

/** A small note under a month when a card bill is missing: it goes away once the bill is imported. */
export function CardGapNote({ month, className }: { month: string | null | undefined; className?: string }) {
  const gaps = useQuery({ queryKey: ["card-gaps"], queryFn: screensApi.cardGaps });
  const text = cardGapNote(gaps.data, month, amount);
  if (!text) return null;
  return (
    <p className={cn("type-caption flex items-center gap-1.5 text-muted-foreground", className)}>
      <Info className="size-3.5 shrink-0" aria-hidden="true" />
      {text}
    </p>
  );
}
