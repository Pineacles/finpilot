import { AccountsSection } from "@/components/settings/accounts-section";
import { AgentKeysSection } from "@/components/settings/agent-keys-section";
import { AppearanceSection } from "@/components/settings/appearance-section";
import { AssistantSection } from "@/components/settings/assistant-section";
import { DataSection } from "@/components/settings/data-section";
import { MailSection } from "@/components/settings/mail-section";
import { PlanningSection } from "@/components/settings/planning-section";
import { SectionNav } from "@/components/settings/section-nav";
import { SecuritySection } from "@/components/settings/security-section";

// Settings: one page of cards with jump links. Each card owns its own form and saves on its own.
// The overview's setup hint links to /settings#planning.

export default function SettingsPage() {
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[200px_minmax(0,720px)] lg:gap-8">
      <SectionNav />
      <div className="flex flex-col gap-4">
        <PlanningSection />
        <AccountsSection />
        <MailSection />
        <AssistantSection />
        <AgentKeysSection />
        <SecuritySection />
        <DataSection />
        <AppearanceSection />
      </div>
    </div>
  );
}
