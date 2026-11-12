"use client";

import { useState } from "react";
import { FileUp } from "lucide-react";
import { ACCEPTED_EXTENSIONS } from "@/lib/settings-logic";
import { cn } from "@/lib/utils";

/** Pick a file or drop one. The input is the real control (keyboard and screen readers); the
 *  dashed area is its label. */
export function DropZone({ onFiles, disabled, compact }: { onFiles: (files: File[]) => void; disabled?: boolean; compact?: boolean }) {
  const [over, setOver] = useState(false);
  return (
    <label
      onDragOver={(e) => { e.preventDefault(); if (!disabled) setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (!disabled) onFiles(Array.from(e.dataTransfer.files));
      }}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed px-4 text-center transition-colors duration-120 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring",
        compact ? "py-6" : "py-12",
        over ? "border-primary bg-accent" : "border-border hover:bg-muted",
        disabled && "pointer-events-none opacity-50",
      )}
    >
      <FileUp className="size-6 text-muted-foreground" aria-hidden="true" />
      <span className="text-[14px]">
        Drop a statement here, or <span className="font-[600] text-accent-foreground underline underline-offset-2">choose a file</span>
      </span>
      <span className="type-meta text-muted-foreground">CSV, PDF or camt.053 XML, up to 20 MB</span>
      <input
        type="file"
        className="sr-only"
        accept={ACCEPTED_EXTENSIONS.join(",")}
        multiple
        disabled={disabled}
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
    </label>
  );
}
