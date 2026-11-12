"use client";

import { useEffect } from "react";

/** Registers the service worker (production only). The worker never touches /api. */
export function PwaRegister() {
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
      // No worker: the app works the same, just without the offline page and the share target.
    });
  }, []);
  return null;
}
