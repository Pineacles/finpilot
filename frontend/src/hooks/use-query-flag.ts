"use client";

import { useCallback, useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

/**
 * Runs `onActivate` once each time the URL gains `?name=1`, then removes the parameter so Back
 * does not reopen it. This is how the Add or import sheet hands over to a screen's own dialog:
 * the sheet links to /transactions?add=1 and the Add dialog opens itself. Must sit under a
 * Suspense boundary (useSearchParams).
 */
export function useQueryFlag(name: string, onActivate: (params: { get(name: string): string | null }) => void): void {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const active = params.get(name) === "1";
  const [handled, setHandled] = useState(false);

  // Derived-state pattern: react to the parameter during render, once per activation.
  if (active && !handled) {
    setHandled(true);
    onActivate(params); // the router's parameters: window.location still holds the old address during a client navigation
  } else if (!active && handled) {
    setHandled(false);
  }

  const clear = useCallback(() => {
    const next = new URLSearchParams(window.location.search);
    next.delete(name);
    const qs = next.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  }, [name, pathname, router]);

  useEffect(() => {
    if (active) clear();
  }, [active, clear]);
}
