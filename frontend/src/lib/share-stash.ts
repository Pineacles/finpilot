// Files shared to the installed app (manifest share_target) are parked by the service worker in
// Cache Storage under SHARE_CACHE. This module reads them back for the /share page and, later,
// for the import flow. Nothing here touches the network.

export const SHARE_CACHE = "fp-share";
/** A parked file is dropped after an hour (the service worker prunes by the same rule). */
export const SHARE_MAX_AGE_MS = 60 * 60 * 1000;

/** True while a file parked at `stashedAt` (epoch ms, the worker's X-Stashed-At header) may still be used. */
export function stashIsFresh(stashedAt: number, now: number): boolean {
  return Number.isFinite(stashedAt) && stashedAt > 0 && now - stashedAt <= SHARE_MAX_AGE_MS;
}

function sizeText(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** What the import screen says about a shared file before anything is read from it. */
export function shareNotice(name: string, bytes: number): string {
  return `A file was shared to FinPilot: ${name}, ${sizeText(bytes)}. Check it?`;
}

export interface SharedFile {
  name: string;
  size: number;
  type: string;
  blob: Blob;
}

export async function readSharedFiles(): Promise<SharedFile[]> {
  if (typeof caches === "undefined") return [];
  const cache = await caches.open(SHARE_CACHE);
  const keys = await cache.keys();
  const files: SharedFile[] = [];
  for (const key of keys) {
    const res = await cache.match(key);
    if (!res) continue;
    if (!stashIsFresh(Number(res.headers.get("X-Stashed-At")), Date.now())) {
      await cache.delete(key);
      continue;
    }
    const blob = await res.blob();
    let name = "shared file";
    try {
      name = decodeURIComponent(res.headers.get("X-File-Name") ?? name);
    } catch {
      // keep the placeholder
    }
    files.push({ name, size: blob.size, type: blob.type, blob });
  }
  return files;
}

export async function clearSharedFiles(): Promise<void> {
  if (typeof caches === "undefined") return;
  const cache = await caches.open(SHARE_CACHE);
  for (const key of await cache.keys()) await cache.delete(key);
}
