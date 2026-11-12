"use client";

import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";

export interface SegmentOption<T extends string> {
  value: T;
  label: React.ReactNode;
  /** Accessible name when the label is an icon or a count. */
  ariaLabel?: string;
}

export interface SegmentedControlProps<T extends string> {
  value: T;
  onValueChange: (value: T) => void;
  options: ReadonlyArray<SegmentOption<T>>;
  /** Accessible name of the group (for example "Chart range"). */
  "aria-label": string;
  size?: "default" | "sm";
  className?: string;
}

/** Single-choice segmented control on ToggleGroup. Active: card fill, accent-foreground text.
 *  Cannot be emptied: pressing the active segment keeps it selected. */
export function SegmentedControl<T extends string>({
  value,
  onValueChange,
  options,
  size = "default",
  className,
  ...rest
}: SegmentedControlProps<T>) {
  return (
    <ToggleGroup
      value={[value]}
      onValueChange={(next) => {
        const v = next[0] as T | undefined;
        if (v) onValueChange(v);
      }}
      spacing={0}
      aria-label={rest["aria-label"]}
      className={cn("w-fit gap-0.5 rounded-lg bg-muted p-[3px]", className)}
    >
      {options.map((o) => (
        <ToggleGroupItem
          key={o.value}
          value={o.value}
          aria-label={o.ariaLabel}
          size={size}
          className={cn(
            "rounded-[9px] px-3 text-muted-foreground aria-pressed:bg-card aria-pressed:text-accent-foreground aria-pressed:shadow-sm data-[pressed]:bg-card data-[pressed]:text-accent-foreground",
            size === "sm" ? "h-7" : "h-9 md:h-8",
          )}
        >
          {o.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}
