// The saved dashboard layout, kept in this browser so the Overview can paint the right widgets on
// the first frame instead of waiting for the settings request. The server stays the source of truth:
// whatever it answers replaces this copy. Cleared on sign-out. No React, node-testable.

const KEY = "fp:dashboard-layout";

export function readLayoutCache(): string | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function writeLayoutCache(raw: string | undefined): void {
  try {
    if (typeof localStorage === "undefined") return;
    if (raw) localStorage.setItem(KEY, raw);
    else localStorage.removeItem(KEY);
  } catch {
    // Storage full or blocked: the layout just loads from the server as before.
  }
}

/** The layout string to render now: the server's once it has answered, else the cached one. */
export function pickLayoutRaw(server: string | undefined, settingsLoaded: boolean, cached: string | null): string | undefined {
  if (settingsLoaded) return server;
  return cached ?? undefined;
}
