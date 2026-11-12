"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { useTheme, type ThemeMode } from "@/lib/theme";

/** System, Light, Dark. The choice persists in localStorage and applies before first paint. */
export function ThemeSwitch({ className }: { className?: string }) {
  const { mode, setMode } = useTheme();
  return (
    <SegmentedControl<ThemeMode>
      aria-label="Theme"
      value={mode}
      onValueChange={setMode}
      className={className}
      options={[
        { value: "system", label: <><Monitor data-icon="inline-start" aria-hidden="true" />System</> },
        { value: "light", label: <><Sun data-icon="inline-start" aria-hidden="true" />Light</> },
        { value: "dark", label: <><Moon data-icon="inline-start" aria-hidden="true" />Dark</> },
      ]}
    />
  );
}
