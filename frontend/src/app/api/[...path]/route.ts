import { NextRequest } from "next/server";

import {
  BodyTooLargeError,
  agentKeyAllowed,
  bodyCapFor,
  capStream,
  clientAddressHeaders,
  declaredLengthTooLarge,
} from "@/lib/proxy-policy";

// Same-origin proxy to the backend. The browser only ever talks to this
// origin; the backend's session cookie, Origin check and rate limiter all
// depend on the request arriving here unchanged, so the headers below are
// forwarded as the client sent them, except the client address headers (see below).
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
];
// The agent key is forwarded only to the phone notification endpoint (see agentKeyAllowed).
const INGEST_ONLY_HEADERS = ["x-api-key"];
// Set by peer-stamp.cjs (a --require preload) from the TCP socket, overwriting any client value.
const PEER_HEADER = "x-fp-peer";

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

function isBodyTooLarge(error: unknown): boolean {
  for (let e = error; e instanceof Error; e = e.cause) {
    if (e instanceof BodyTooLargeError) return true;
  }
  return false;
}

async function handler(req: NextRequest) {
  const url = backendUrl(req);
  if (!url) return Response.json({ detail: "Bad path" }, { status: 400 });

  // Assistants call the agent API on its loopback port, never through the public web port.
  const pathname = req.nextUrl.pathname;
  if (!agentKeyAllowed(pathname, req.headers.has("x-api-key"))) {
    return Response.json({ detail: "Not found" }, { status: 404 });
  }

  // Refuse oversized bodies before streaming them on; the backend enforces the same caps.
  const cap = bodyCapFor(pathname);
  if (declaredLengthTooLarge(req.headers.get("content-length"), cap)) {
    return Response.json({ detail: "Request body too large" }, { status: 413 });
  }

  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = req.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  if (pathname.startsWith("/api/ingest/")) {
    for (const name of INGEST_ONLY_HEADERS) {
      const value = req.headers.get(name);
      if (value !== null) headers.set(name, value);
    }
  }

  // The client address for the backend's rate limiter and lockout (it reads exactly these two
  // headers). They are SET here, never appended to: whatever the client sent is dropped unless
  // our own TCP peer is on a private or loopback address (the tunnel) and TRUST_PROXY_HEADERS is on.
  const forwarded = clientAddressHeaders({
    trustProxyHeaders: TRUST_PROXY_HEADERS,
    peer: req.headers.get(PEER_HEADER),
    cfConnectingIp: req.headers.get("cf-connecting-ip"),
    xForwardedFor: req.headers.get("x-forwarded-for"),
  });
  for (const [name, value] of Object.entries(forwarded)) headers.set(name, value);

  const hasBody = req.method !== "GET" && req.method !== "HEAD" && req.body !== null;
  const body = hasBody ? req.body!.pipeThrough(capStream(cap)) : undefined;

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: req.method,
      headers,
      body,
      // Required by undici when the body is a stream.
      ...(hasBody ? { duplex: "half" } : {}),
      redirect: "manual",
      cache: "no-store",
    } as RequestInit);
  } catch (error) {
    if (isBodyTooLarge(error)) return Response.json({ detail: "Request body too large" }, { status: 413 });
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
