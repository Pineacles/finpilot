"use client";

import { useState } from "react";
import { Check } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ToneDot } from "@/components/fp/card-heading";
import { TONE_COUNT, toneSlot } from "@/lib/tone";
import { cn } from "@/lib/utils";

/** The six data hues. A category keeps its hue on every chart and list (DESIGN.md section 2b). */
export function ColorPicker({
  name, value, onPick, disabled,
}: {
  name: string;
  /** 0 to 5, or null while the category has no hue yet. */
  value: number | null;
  onPick: (index: number) => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        disabled={disabled}
        aria-label={`Colour of ${name}: ${value === null ? "none" : `hue ${value + 1}`}. Change`}
        className="flex size-11 shrink-0 items-center justify-center rounded-lg outline-none transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring md:size-9"
      >
        <span className="tone-dot !size-3.5" data-tone={value === null ? "cm" : toneSlot(value)} aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-auto">
        <div role="radiogroup" aria-label={`Colour of ${name}`} className="flex gap-1.5">
          {Array.from({ length: TONE_COUNT }, (_, i) => (
            <button
              key={i}
              type="button"
              role="radio"
              aria-checked={value === i}
              aria-label={`Hue ${i + 1}`}
              onClick={() => { onPick(i); setOpen(false); }}
              className={cn(
                "relative flex size-11 items-center justify-center rounded-full border-2 outline-none transition-transform focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring md:size-9",
                value === i ? "border-foreground" : "border-transparent hover:scale-105",
              )}
            >
              <span className="tone-dot !size-6" data-tone={toneSlot(i)} />
              {value === i && <Check className="absolute size-3.5 text-[var(--tone-ink,#fff)] mix-blend-difference" aria-hidden="true" />}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}

export { ToneDot };
