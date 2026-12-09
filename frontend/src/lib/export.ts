// Data export helpers. Pure (no React, no DOM) so node --test can run export.test.mjs.
// The routes are documented in docs/export.md.

import type { ListQuery } from "./activity-query.ts";

export const EXPORT_ALL_URL = "/api/export/all.zip";

/** The CSV route for the Activity list's current filter. `bom` adds a byte order mark so Excel reads
 *  the umlauts of Swiss merchants correctly. */
export function transactionsCsvUrl(query: ListQuery, bom = true): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  if (bom) params.set("bom", "true");
  const qs = params.toString();
  return `/api/export/transactions.csv${qs ? `?${qs}` : ""}`;
}

/** The file name from a Content-Disposition header, or the fallback. Only plain ASCII names that the
 *  backend sets are read; anything with a path in it is refused. */
export function filenameFrom(disposition: string | null, fallback: string): string {
  const match = disposition?.match(/filename="([A-Za-z0-9._-]+)"/);
  return match ? match[1] : fallback;
}

/** "3.4 MB", "820 KB", "12 B". */
export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** What to tell the person when the route answered with an error. */
export function exportErrorMessage(status: number): string {
  if (status === 429) return "Too many exports in the last hour. Try again later.";
  if (status === 401) return "Your session ended. Sign in again.";
  return "The export could not be created. Try again in a moment.";
}
