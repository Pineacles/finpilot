"use client";

import { Palette } from "lucide-react";
import { ThemeSwitch } from "@/components/fp/theme-switch";
import { SettingsCard } from "@/components/settings/fields";

export function AppearanceSection() {
  return (
    <SettingsCard id="appearance" icon={Palette} title="Appearance" description="System follows your device. Your choice is kept in this browser.">
      <ThemeSwitch />
    </SettingsCard>
  );
}
