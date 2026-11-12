"use client";

import { useEffect, useState } from "react";
import { Toaster } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";
import { SidebarProvider } from "@/components/ui/sidebar";
import { OfflineBar } from "@/components/fp/states";
import { AddSheetProvider } from "@/components/shell/add-sheet";
import { AppSidebar } from "@/components/shell/app-sidebar";
import { PageHeader } from "@/components/shell/page-header";
import { SettingsTabs } from "@/components/shell/settings-tabs";
import { TabBar } from "@/components/shell/tab-bar";
import { useMediaQuery } from "@/hooks/use-media-query";

/**
 * The signed-in shell: floating glass sidebar (desktop, icon rail on tablets), floating tab bar
 * (phone), page header, skip link, offline bar and toasts. Pages render inside <main id="main">.
 * Breakpoints: phone under 768, tablet 768 to 1023 (rail), desktop from 1024, content capped at
 * 1320px from 1600.
 */
export function AppShell({ children }: { children: React.ReactNode }) {
  const wide = useMediaQuery("(min-width: 1024px)", true);
  // First load only: `.enter` cards animate while this is set, never on later navigations.
  const [firstLoad, setFirstLoad] = useState(true);
  useEffect(() => {
    const t = setTimeout(() => setFirstLoad(false), 1000);
    return () => clearTimeout(t);
  }, []);

  return (
    <TooltipProvider>
      <Toaster>
        <AddSheetProvider>
          <SidebarProvider open={wide} onOpenChange={() => {}}>
            <a
              href="#main"
              className="sr-only z-50 rounded-lg bg-foreground px-4 py-2 text-background focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
            >
              Skip to main content
            </a>
            <AppSidebar />
            <div className="flex min-w-0 flex-1 flex-col">
              <OfflineBar />
              <main
                id="main"
                tabIndex={-1}
                data-first-load={firstLoad ? "" : undefined}
                className="mx-auto w-full min-w-0 px-[18px] pt-[calc(54px+env(safe-area-inset-top))] pb-[calc(112px+env(safe-area-inset-bottom))] outline-none md:px-6 md:pt-6 md:pb-9 lg:px-9 min-[1600px]:max-w-[1320px]"
              >
                <PageHeader />
                <SettingsTabs />
                {children}
              </main>
            </div>
            <TabBar />
          </SidebarProvider>
        </AddSheetProvider>
      </Toaster>
    </TooltipProvider>
  );
}
