import { isIP } from "node:net";

// Pure decisions of the same-origin API proxy (src/app/api/[...path]/route.ts). Kept free of
// Next imports and of type-only-unsafe syntax so `node --test` can run them directly.

// Mirrors backend/app/core/body_limit.py: the backend enforces these again, the proxy only
// stops oversized requests early instead of streaming them through.
const MULTIPART_OVERHEAD = 64 * 1024;
export const DEFAULT_BODY_CAP = 64 * 1024;
export const INGEST_BODY_CAP = 8 * 1024;
const STATEMENT_UPLOAD_CAP = 20 * 1024 * 1024 + MULTIPART_OVERHEAD;
const BROKER_UPLOAD_CAP = 10 * 1024 * 1024 + MULTIPART_OVERHEAD;

// One photo or PDF of a QR-bill (the backend caps it at 8 MB too).
const QR_SCAN_PATH = "/api/dashboard/qr-bills/scan";
const QR_SCAN_CAP = 8 * 1024 * 1024 + MULTIPART_OVERHEAD;

const STATEMENT_UPLOAD_PATHS = new Set([
  "/api/import/csv",
  "/api/import/csv/preview",
  "/api/import/csv/mapped",
  "/api/imports",
  "/api/imports/preview",
  "/api/agent/imports",
  "/api/agent/imports/preview",
]);
const BROKER_UPLOAD_PATHS = new Set([
  "/api/dashboard/portfolio/imports/preview",
  "/api/dashboard/portfolio/imports/commit",
  "/api/agent/portfolio/imports/preview",
  "/api/agent/portfolio/imports/commit",
]);

// Request headers passed through by the proxy (an allowlist, so hop-by-hop headers such as
// connection, transfer-encoding, upgrade or host never reach the backend). `idempotency-key` must
// get through: the backend uses it to make a repeated money move or import safe to retry.
export const FORWARD_REQUEST_HEADERS = [
  "cookie",
  "origin",
  "sec-fetch-site",
  "sec-fetch-mode",
  "content-type",
  "content-length",
  "accept",
  "user-agent",
  "x-request-id",
  "idempotency-key",
];

export const INGEST_PREFIX = "/api/ingest/";

function trimmed(pathname: string): string {
  return pathname.replace(/\/+$/, "") || "/";
}

export function bodyCapFor(pathname: string): number {
  const path = trimmed(pathname);
  if (STATEMENT_UPLOAD_PATHS.has(path)) return STATEMENT_UPLOAD_CAP;
  if (BROKER_UPLOAD_PATHS.has(path)) return BROKER_UPLOAD_CAP;
  if (path === QR_SCAN_PATH) return QR_SCAN_CAP;
  if (path === "/api/ingest/notifications") return INGEST_BODY_CAP;
  return DEFAULT_BODY_CAP;
}

// True when the declared Content-Length is missing-or-fine (false), or over the cap / malformed (true).
export function declaredLengthTooLarge(contentLength: string | null, cap: number): boolean {
  if (contentLength === null) return false;
  if (!/^\d+$/.test(contentLength)) return true;
  return Number(contentLength) > cap;
}

// The agent API (X-API-Key) is not reachable through the public web port: a request that carries
// a key is refused everywhere except the phone notification forwarder under /api/ingest/.
export function agentKeyAllowed(pathname: string, hasApiKey: boolean): boolean {
  return !hasApiKey || pathname.startsWith(INGEST_PREFIX);
}

function parseIPv4(value: string): number[] | null {
  if (isIP(value) !== 4) return null;
  return value.split(".").map(Number);
}

// A syntactically valid IP address (v4, or v6 without zone), or null.
export function parseIp(raw: string | null | undefined): string | null {
  const value = (raw ?? "").trim();
  if (!value || value.length > 45 || !isIP(value)) return null;
  return value.toLowerCase();
}

// Loopback, private (RFC 1918, unique local) or link-local: a peer on our own side of the proxy.
export function isInternalAddress(ip: string | null | undefined): boolean {
  let value = parseIp(ip);
  if (!value) return false;
  const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/.exec(value);
  if (mapped) value = mapped[1];
  const v4 = parseIPv4(value);
  if (v4) {
    const [a, b] = v4;
    return a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 169 && b === 254);
  }
  if (value === "::1") return true;
  return /^f[cd][0-9a-f]{2}:/.test(value) || /^fe[89ab][0-9a-f]:/.test(value);
}

export interface ClientHeaderInput {
  trustProxyHeaders: boolean;
  // Address of the TCP peer that connected to this web server (stamped by peer-stamp.cjs).
  peer: string | null;
  cfConnectingIp: string | null;
  xForwardedFor: string | null;
}

// Headers that tell the backend the real client address (the two it reads in core/client_ip.py).
// Taken from the tunnel's headers only when TRUST_PROXY_HEADERS is on AND our own peer is on a
// private or loopback address (the tunnel or a local proxy); otherwise client-supplied values are
// discarded and the backend rate-limits by the proxy address alone.
export function clientAddressHeaders(input: ClientHeaderInput): Record<string, string> {
  if (!input.trustProxyHeaders || !isInternalAddress(input.peer)) return {};
  const out: Record<string, string> = {};
  const cf = parseIp(input.cfConnectingIp);
  if (cf) out["cf-connecting-ip"] = cf;
  const chain = (input.xForwardedFor ?? "")
    .split(",")
    .map((p) => parseIp(p))
    .filter((p): p is string => p !== null);
  if (chain.length > 0) out["x-forwarded-for"] = chain.join(", ");
  return out;
}

export class BodyTooLargeError extends Error {
  constructor() {
    super("request body too large");
  }
}

// Passes bytes through and errors the stream once more than `cap` bytes went by.
export function capStream(cap: number): TransformStream<Uint8Array, Uint8Array> {
  let seen = 0;
  return new TransformStream<Uint8Array, Uint8Array>({
    transform(chunk, controller) {
      seen += chunk.byteLength;
      if (seen > cap) {
        controller.error(new BodyTooLargeError());
        return;
      }
      controller.enqueue(chunk);
    },
  });
}
