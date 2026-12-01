"use client";

import { useEffect, useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";

// The path the user just asked for. Navigation marks the tapped item at once, before the new route
// has loaded, so the sidebar and tab bar never lag a second behind the tap.

let target: string | null = null;
const listeners = new Set<() => void>();

function emit() {
  for (const l of listeners) l();
}

/** Call from a nav link's onClick with its href. */
export function setNavTarget(href: string) {
  target = href;
  emit();
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

/** The path to highlight: the one being opened, else the current one. */
export function useNavTarget(): string {
  const pathname = usePathname();
  const pending = useSyncExternalStore(subscribe, () => target, () => null);
  useEffect(() => {
    // Arrived (or went elsewhere, for example with Back): the real path wins again.
    if (target !== null) {
      target = null;
      emit();
    }
  }, [pathname]);
  return pending ?? pathname;
}
