"use client";

import { createContext, useContext, useEffect, ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { api, ApiError, type Me } from "./api";
import { clearSharedFiles } from "./share-stash";
import { writeLayoutCache } from "./layout-cache";

// The session lives in an HttpOnly cookie that only the backend sets and
// clears. The signed-in state is whatever GET /api/auth/me says.
interface AuthCtx {
  isAuthenticated: boolean;
  isLoading: boolean;
  user: Me | null;
  login: (email: string, password: string) => Promise<"ok" | "totp_required">;
  verifyTotp: (input: { code: string } | { recovery_code: string }) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthCtx>({
  isAuthenticated: false,
  isLoading: true,
  user: null,
  login: async () => "ok",
  verifyTotp: async () => {},
  logout: async () => {},
});

export const ME_KEY = ["me"] as const;

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();

  const { data, isLoading } = useQuery({
    queryKey: ME_KEY,
    queryFn: async () => {
      try {
        return await api.me();
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) return null;
        throw err;
      }
    },
    retry: false,
    staleTime: 60_000,
  });

  // A cookie that is present but no longer valid (expired, revoked, signed out
  // elsewhere): the proxy only checks for presence, so send the user to /login.
  useEffect(() => {
    if (!isLoading && !data && pathname !== "/login") {
      const here = window.location.pathname + window.location.search;
      router.replace(here === "/" ? "/login" : `/login?next=${encodeURIComponent(here)}`);
    }
  }, [isLoading, data, pathname, router]);

  const finishLogin = async () => {
    await queryClient.invalidateQueries({ queryKey: ME_KEY });
  };

  const login = async (email: string, password: string) => {
    const { status } = await api.login(email, password);
    if (status === "ok") await finishLogin();
    return status;
  };

  const verifyTotp = async (input: { code: string } | { recovery_code: string }) => {
    await api.totp(input);
    await finishLogin();
  };

  const logout = async () => {
    try {
      await api.logout();
    } finally {
      // Drop every cached answer of the previous user, and any file shared to the app that was never
      // imported, before showing /login.
      queryClient.clear();
      writeLayoutCache(undefined);
      await clearSharedFiles().catch(() => undefined);
      router.push("/login");
    }
  };

  return (
    <AuthContext.Provider
      value={{ isAuthenticated: !!data, isLoading, user: data ?? null, login, verifyTotp, logout }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
