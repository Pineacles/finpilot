"use client";

import { useId } from "react";
import { motion } from "motion/react";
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
  /** Pointer, focus or touch on a segment before it is chosen (to warm what it opens). */
  onIntent?: (value: T) => void;
}

/** Single-choice segmented control on ToggleGroup. Active: raised control fill, foreground text.
 *  Cannot be emptied: pressing the active segment keeps it selected. */
export function SegmentedControl<T extends string>({
  value,
  onValueChange,
  options,
  size = "default",
  className,
  onIntent,
  ...rest
}: SegmentedControlProps<T>) {
  // The selected segment's fill slides to the new segment (shared layout, 220 ms ease-out).
  const pill = useId();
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
          onPointerEnter={onIntent ? () => onIntent(o.value) : undefined}
          onFocus={onIntent ? () => onIntent(o.value) : undefined}
          onTouchStart={onIntent ? () => onIntent(o.value) : undefined}
          className={cn(
            "relative isolate min-w-11 rounded-[9px] px-3 text-muted-foreground transition-colors duration-150 hover:bg-transparent hover:text-foreground aria-pressed:bg-transparent aria-pressed:font-semibold aria-pressed:text-foreground data-[pressed]:bg-transparent data-[pressed]:text-foreground",
            size === "sm" ? "h-11 md:h-7 md:pointer-coarse:h-11" : "h-11 md:h-8 md:pointer-coarse:h-11",
          )}
        >
          {o.value === value && (
            <motion.span
              layoutId={pill}
              aria-hidden="true"
              className="absolute inset-0 -z-10 rounded-[9px] bg-control shadow-[0_1px_2px_rgb(0_0_0/.12),inset_0_1px_0_var(--sheen)]"
              transition={{ type: "tween", duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
            />
          )}
          {o.label}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  );
}
