// FinPilot service worker. Deliberately small:
// - it precaches one offline page and serves it when a page navigation fails;
// - it never caches or answers /api requests (financial data is never stored by the worker);
// - it receives files shared to the app (Web Share Target, POST /share-target) and parks them in a
//   cache for the import flow to pick up from the /share page.
const SHELL_CACHE = "fp-shell-v1";
const SHARE_CACHE = "fp-share";
const OFFLINE_URL = "/offline.html";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.add(OFFLINE_URL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== SHELL_CACHE && k !== SHARE_CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

async function receiveSharedFiles(request) {
  const form = await request.formData();
  const files = form.getAll("statement").filter((f) => typeof f === "object" && f !== null && "name" in f);
  const cache = await caches.open(SHARE_CACHE);
  for (const key of await cache.keys()) await cache.delete(key);
  let i = 0;
  for (const file of files) {
    await cache.put(
      new Request(`${self.location.origin}/share-files/${i}`),
      new Response(file, {
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          "X-File-Name": encodeURIComponent(file.name),
        },
      }),
    );
    i += 1;
  }
  return Response.redirect(`/share?received=${files.length}`, 303);
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // Never touch the API: no caching, no offline answers.
  if (url.pathname.startsWith("/api/")) return;

  if (request.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(receiveSharedFiles(request).catch(() => Response.redirect("/share?received=0", 303)));
    return;
  }

  if (request.method === "GET" && request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => (await caches.match(OFFLINE_URL)) || new Response("Offline", { status: 503 })),
    );
  }
});
