// Files shared to the installed app (manifest share_target) are parked by the service worker in
// Cache Storage under SHARE_CACHE. This module reads them back for the /share page and, later,
// for the import flow. Nothing here touches the network.

export const SHARE_CACHE = "fp-share";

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
