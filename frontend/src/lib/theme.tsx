"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore } from "react";

// Theme preference: "system" (follow the OS), "light" or "dark". It persists in localStorage
// under `theme` (absent means "system"; "light" and "dark" were already stored by the old
// toggle). The `dark` class on <html> is the single switch the CSS reads. THEME_INIT_SCRIPT
// applies it before first paint so there is no flash.

export type ThemeMode = "system" | "light" | "dark";
export const THEME_KEY = "theme";
export const THEME_COLORS = { light: "#eef0f5", dark: "#070810" } as const;

/** Inline script for <head>. Kept as a string so layout.tsx can emit it with the CSP nonce. */
export const THEME_INIT_SCRIPT = `(function(){try{var s=localStorage.getItem("${THEME_KEY}");var d=s==="dark"||(s!=="light"&&matchMedia("(prefers-color-scheme: dark)").matches);var r=document.documentElement;r.classList.toggle("dark",d);r.style.colorScheme=d?"dark":"light";var c=d?"${THEME_COLORS.dark}":"${THEME_COLORS.light}";var m=document.querySelectorAll('meta[name="theme-color"]');for(var i=0;i<m.length;i++){m[i].removeAttribute("media");m[i].setAttribute("content",c)}}catch(e){}})();`;

type Listener = () => void;
const listeners = new Set<Listener>();

function subscribe(cb: Listener) {
  listeners.add(cb);
  window.addEventListener("storage", cb);
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  mq.addEventListener("change", cb);
  return () => {
    listeners.delete(cb);
    window.removeEventListener("storage", cb);
    mq.removeEventListener("change", cb);
  };
}

function readMode(): ThemeMode {
  try {
    const v = localStorage.getItem(THEME_KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

function systemDark(): boolean {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

// One string snapshot ("mode|resolved") so useSyncExternalStore compares by value.
function snapshot(): string {
  const mode = readMode();
  const dark = mode === "dark" || (mode === "system" && systemDark());
  return `${mode}|${dark ? "dark" : "light"}`;
}

interface ThemeContextValue {
  mode: ThemeMode;
  resolved: "light" | "dark";
  setMode: (mode: ThemeMode) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const snap = useSyncExternalStore(subscribe, snapshot, () => "system|light");
  const [mode, resolved] = snap.split("|") as [ThemeMode, "light" | "dark"];

  // Keep <html> and the theme-color meta in step with the resolved theme.
  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", resolved === "dark");
    root.style.colorScheme = resolved;
    document.querySelectorAll('meta[name="theme-color"]').forEach((m) => {
      m.removeAttribute("media");
      m.setAttribute("content", THEME_COLORS[resolved]);
    });
  }, [resolved]);

  const setMode = useCallback((next: ThemeMode) => {
    try {
      if (next === "system") localStorage.removeItem(THEME_KEY);
      else localStorage.setItem(THEME_KEY, next);
    } catch {
      // Storage blocked: the choice applies for this page only.
    }
    listeners.forEach((l) => l());
  }, []);

  const value = useMemo(() => ({ mode, resolved, setMode }), [mode, resolved, setMode]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used inside ThemeProvider");
  return ctx;
}
