"use client";

import { ViewTransition, useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { LazyMotion, MotionConfig } from "motion/react";
import { Toaster } from "@/components/ui/toast";
import { TooltipProvider } from "@/components/ui/tooltip";
import { SidebarProvider } from "@/components/ui/sidebar";
import { OfflineBar } from "@/components/fp/states";
import { AddSheetProvider } from "@/components/shell/add-sheet";
import { AppSidebar } from "@/components/shell/app-sidebar";
import { PageHeader } from "@/components/shell/page-header";
import { SettingsTabs } from "@/components/shell/settings-tabs";
import { DocumentTitle, HeaderSlotsProvider } from "@/components/shell/page-actions";
import { titleFor } from "@/lib/nav";
import { PlanTabs } from "@/components/plan/plan-tabs";
import { TabBar } from "@/components/shell/tab-bar";
import { useMediaQuery } from "@/hooks/use-media-query";
import { useAuth } from "@/lib/auth";
import { useQueryClient } from "@tanstack/react-query";
import { prefetchRoute } from "@/hooks/prefetch";

/** Once signed in, warms the queries most screens start from, in parallel with whatever the page
 *  itself asks for, then (when the browser is idle) the Activity list, the biggest one. Renders nothing. */
function ShellPrefetch() {
  const qc = useQueryClient();
  const { isAuthenticated } = useAuth();
  useEffect(() => {
    if (!isAuthenticated) return;
    prefetchRoute(qc, "/");
    prefetchRoute(qc, "/review");
    const idle = (window as Window & { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }).requestIdleCallback;
    const run = () => prefetchRoute(qc, "/transactions");
    const handle = idle ? idle(run, { timeout: 4000 }) : window.setTimeout(run, 2000);
    return () => {
      if (!idle) clearTimeout(handle);
    };
  }, [isAuthenticated, qc]);
  return null;
}

/**
 * The signed-in shell: floating glass sidebar (desktop, icon rail on tablets), floating tab bar
 * (phone), page header, skip link, offline bar and toasts. Pages render inside <main id="main">.
 * Breakpoints: phone under 768, tablet 768 to 1023 (rail), desktop from 1024, content capped at
 * 1320px from 1600.
 */
const loadMotionFeatures = () => import("./motion-features").then((mod) => mod.default);

export function AppShell({ children }: { children: React.ReactNode }) {
  const wide = useMediaQuery("(min-width: 1024px)", true);
  const pathname = usePathname();
  // First load only: `.enter` cards animate while this is set, never on later navigations.
  const [firstLoad, setFirstLoad] = useState(true);
  useEffect(() => {
    const t = setTimeout(() => setFirstLoad(false), 1000);
    return () => clearTimeout(t);
  }, []);

  return (
    <MotionConfig reducedMotion="user">
    <LazyMotion features={loadMotionFeatures}>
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
            <ShellPrefetch />
            <AppSidebar />
            <div className="flex min-w-0 flex-1 flex-col">
              <OfflineBar />
              <main
                id="main"
                tabIndex={-1}
                data-first-load={firstLoad ? "" : undefined}
                className="mx-auto w-full min-w-0 px-[18px] pt-[calc(54px+env(safe-area-inset-top))] pb-[calc(112px+env(safe-area-inset-bottom))] outline-none md:px-6 md:pt-6 md:pb-9 lg:px-9 min-[1600px]:max-w-[1320px]"
              >
                {/* Keyed by route: on navigation the old page fades out and the new one settles in
                    (view transition classes page-out and page-in in globals.css). */}
                <HeaderSlotsProvider>
                  <DocumentTitle fallback={titleFor(pathname)} />
                  {/* The header row stays; its text crossfades in place. */}
                  <ViewTransition update="header-swap" default="none">
                    <div>
                      <PageHeader />
                    </div>
                  </ViewTransition>
                  <SettingsTabs />
                  <PlanTabs />
                  {/* Keyed by route: on navigation the old page fades out and the new one settles
                      in (view transition classes page-out and page-in in globals.css). */}
                  <ViewTransition key={pathname} enter="page-in" exit="page-out" default="none">
                    <div>{children}</div>
                  </ViewTransition>
                </HeaderSlotsProvider>
              </main>
            </div>
            <TabBar />
          </SidebarProvider>
        </AddSheetProvider>
      </Toaster>
    </TooltipProvider>
    </LazyMotion>
    </MotionConfig>
  );
}
