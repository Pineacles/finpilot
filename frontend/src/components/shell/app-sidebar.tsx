"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronsUpDown, Settings } from "lucide-react";
import { DropdownMenu, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import { BrandMark } from "@/components/fp/brand-mark";
import { UserAvatar, UserMenuContent } from "@/components/shell/user-menu";
import { useAuth } from "@/lib/auth";
import { DESKTOP_NAV, SETTINGS_NAV, isActive } from "@/lib/nav";
import { useReviewCount } from "@/hooks/use-review-count";

/** Desktop and tablet navigation: floating glass sidebar, collapsing to the 76px icon rail on tablets. */
export function AppSidebar() {
  const pathname = usePathname();
  const { user } = useAuth();
  const review = useReviewCount();
  const settingsActive = SETTINGS_NAV.some((i) => isActive(pathname, i));

  return (
    <Sidebar variant="floating" collapsible="icon" aria-label="Main">
      <SidebarHeader className="px-3 pt-4 pb-2">
        <div className="flex items-center gap-2.5 group-data-[collapsible=icon]:justify-center" translate="no">
          <BrandMark />
          <span className="text-[16px] font-[650] tracking-[-0.01em] group-data-[collapsible=icon]:hidden">FinPilot</span>
        </div>
      </SidebarHeader>

      <SidebarContent className="px-2">
        <SidebarGroup className="p-0">
          <SidebarGroupContent>
            <SidebarMenu>
              {DESKTOP_NAV.map((item) => {
                const active = isActive(pathname, item);
                const Icon = item.icon;
                return (
                  <SidebarMenuItem key={item.href}>
                    <SidebarMenuButton
                      render={<Link href={item.href} />}
                      isActive={active}
                      aria-current={active ? "page" : undefined}
                      tooltip={item.label}
                    >
                      <Icon aria-hidden="true" />
                      <span className="group-data-[collapsible=icon]:hidden">{item.label}</span>
                    </SidebarMenuButton>
                    {item.badge === "review" && review > 0 && (
                      <SidebarMenuBadge className="rounded-full bg-primary px-1.5 text-primary-foreground peer-hover/menu-button:text-primary-foreground peer-data-active/menu-button:text-primary-foreground">
                        {review}
                      </SidebarMenuBadge>
                    )}
                  </SidebarMenuItem>
                );
              })}
            </SidebarMenu>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>

      <SidebarFooter className="gap-1 px-2 pb-3">
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton
              render={<Link href="/settings" />}
              isActive={settingsActive}
              aria-current={settingsActive ? "page" : undefined}
              tooltip="Settings"
            >
              <Settings aria-hidden="true" />
              <span className="group-data-[collapsible=icon]:hidden">Settings</span>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem>
            <DropdownMenu>
              <DropdownMenuTrigger
                render={<SidebarMenuButton size="lg" tooltip={user?.display_name ?? "Account"} aria-label="Account menu" />}
              >
                <UserAvatar className="size-8" />
                <span className="flex min-w-0 flex-1 flex-col text-left leading-tight group-data-[collapsible=icon]:hidden">
                  <span className="truncate text-[13.5px] font-semibold">{user?.display_name ?? "Account"}</span>
                  <span className="truncate type-caption text-muted-foreground">{user?.email ?? ""}</span>
                </span>
                <ChevronsUpDown className="size-4 text-muted-foreground group-data-[collapsible=icon]:hidden" aria-hidden="true" />
              </DropdownMenuTrigger>
              <UserMenuContent side="right" />
            </DropdownMenu>
          </SidebarMenuItem>
        </SidebarMenu>
      </SidebarFooter>
    </Sidebar>
  );
}
