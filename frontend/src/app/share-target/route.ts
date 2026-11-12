// Web Share Target endpoint (manifest share_target). With the service worker active, the worker
// answers the POST itself and this handler is never reached. Without it (worker not yet
// installed), this handler acknowledges the file by name so /share can say what arrived; the
// file itself is not kept, because the server holds no state for it.

const MAX_BYTES = 21 * 1024 * 1024;

export async function POST(request: Request): Promise<Response> {
  const declared = Number(request.headers.get("content-length") ?? "0");
  if (declared > MAX_BYTES) return new Response("File too large", { status: 413 });

  let name = "";
  try {
    const form = await request.formData();
    const file = form.get("statement");
    if (file instanceof File) name = file.name.slice(0, 200);
  } catch {
    return new Response("Bad request", { status: 400 });
  }
  const qs = new URLSearchParams({ received: name ? "1" : "0", ...(name ? { name } : {}), kept: "0" });
  // A relative Location keeps the public host, whatever address the app listens on.
  return new Response(null, { status: 303, headers: { Location: `/share?${qs}` } });
}
