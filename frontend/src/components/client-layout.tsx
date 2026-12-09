"use client";

import { useState } from "react";
import { usePathname } from "next/navigation";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/lib/auth";
import { ThemeProvider } from "@/lib/theme";
import { AppShell } from "@/components/shell/app-shell";
import { PwaRegister } from "@/components/pwa-register";

export function ClientLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isLogin = pathname === "/login";
  const isPublic = pathname.startsWith("/p/");

  // One QueryClient per mounted app (not per render): standard Next.js App
  // Router pattern to avoid sharing state across requests/users.
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            // Screens paint from cache at once and refresh quietly: data counts as fresh for a
            // minute and stays cached for half an hour (the default would drop it after five).
            staleTime: 60_000,
            gcTime: 30 * 60_000,
            refetchOnWindowFocus: false,
          },
        },
      }),
  );

  let body: React.ReactNode;
  if (isPublic) {
    body = (
      <QueryClientProvider client={queryClient}>
        <main className="min-h-screen">{children}</main>
      </QueryClientProvider>
    );
  } else if (isLogin) {
    body = (
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <main className="flex min-h-screen items-center justify-center">{children}</main>
        </AuthProvider>
      </QueryClientProvider>
    );
  } else {
    body = (
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <AppShell>{children}</AppShell>
        </AuthProvider>
      </QueryClientProvider>
    );
  }

  return (
    <ThemeProvider>
      {body}
      <PwaRegister />
    </ThemeProvider>
  );
}
