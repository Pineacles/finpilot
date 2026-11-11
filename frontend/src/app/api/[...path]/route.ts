import { NextRequest } from "next/server";

// Same-origin proxy to the backend. The browser only ever talks to this
// origin; the backend's session cookie, Origin check and rate limiter all
// depend on the request arriving here unchanged, so the headers below are
// forwarded as the client sent them and nothing is synthesized.
//
// In Docker: API_URL=http://api:8000 (internal network)
// Local dev: falls back to localhost:8001
const API_URL = process.env.API_URL || "http://localhost:8001";
const API_BASE = new URL(API_URL);

const TRUST_PROXY_HEADERS = ["1", "true", "yes"].includes(
  (process.env.TRUST_PROXY_HEADERS || "").toLowerCase(),
);

// Request headers passed through (an allowlist, so hop-by-hop headers such as
// connection, transfer-encoding, upgrade or host never reach the backend).
const FORWARD_REQUEST_HEADERS = [
  "cookie",
  "origin",
  "sec-fetch-site",
  "sec-fetch-mode",
  "content-type",
  "content-length",
  "accept",
  "user-agent",
  "x-request-id",
  "x-api-key",
];

// Response headers passed back. Set-Cookie is handled separately.
const FORWARD_RESPONSE_HEADERS = [
  "content-type",
  "content-disposition",
  "cache-control",
  "retry-after",
  "x-request-id",
];

// Build the backend URL, or null when the path could leave /api.
function backendUrl(req: NextRequest): URL | null {
  const rawPath = req.nextUrl.pathname;
  if (!rawPath.startsWith("/api/")) return null;
  for (const segment of rawPath.split("/")) {
    let decoded: string;
    try {
      decoded = decodeURIComponent(segment);
    } catch {
      return null;
    }
    if (decoded === "." || decoded === ".." || /[\\/\0]/.test(decoded)) return null;
  }
  const url = new URL(rawPath + req.nextUrl.search, API_BASE);
  if (url.origin !== API_BASE.origin || !url.pathname.startsWith("/api/")) return null;
  return url;
}

async function handler(req: NextRequest) {
  const url = backendUrl(req);
  if (!url) return Response.json({ detail: "Bad path" }, { status: 400 });

  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = req.headers.get(name);
    if (value !== null) headers.set(name, value);
  }

  // Forward the client address for the backend rate limiter only when the
  // operator says a trusted proxy (e.g. Cloudflare) sets these headers; the
  // backend (core/client_ip.py) reads exactly these two. Otherwise a client
  // could send its own and pick its rate-limit bucket.
  if (TRUST_PROXY_HEADERS) {
    const cfIp = req.headers.get("cf-connecting-ip");
    if (cfIp) headers.set("cf-connecting-ip", cfIp);
    const xff = req.headers.get("x-forwarded-for");
    if (xff) headers.set("x-forwarded-for", xff);
  }

  const hasBody = req.method !== "GET" && req.method !== "HEAD" && req.body !== null;

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: req.method,
      headers,
      body: hasBody ? req.body : undefined,
      // Required by undici when the body is a stream.
      ...(hasBody ? { duplex: "half" } : {}),
      redirect: "manual",
      cache: "no-store",
    } as RequestInit);
  } catch {
    return Response.json({ detail: "Backend unavailable" }, { status: 502 });
  }

  const out = new Headers();
  for (const name of FORWARD_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value !== null) out.set(name, value);
  }
  for (const cookie of upstream.headers.getSetCookie()) out.append("set-cookie", cookie);

  return new Response(upstream.body, { status: upstream.status, headers: out });
}

export const dynamic = "force-dynamic";
export const GET = handler;
export const POST = handler;
export const PUT = handler;
export const PATCH = handler;
export const DELETE = handler;
