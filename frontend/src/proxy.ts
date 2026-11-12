import { NextRequest, NextResponse } from "next/server";

// Runs on every request (Next 16 "proxy", formerly middleware). It does two
// things: a UX-only redirect for visitors without a session cookie, and the
// per-request nonce CSP plus the other security headers (revival plan D.9).
// Real authentication is the backend's job; a forged cookie gets a page shell
// and nothing else, because every API call is checked server side.

// The backend names the cookie `__Host-fp_session` (Secure) or, in development
// with COOKIE_SECURE=false, `fp_session`.
const SESSION_COOKIES = ["__Host-fp_session", "fp_session"];

// The PWA files (manifest, service worker, offline page, icons) are static and must load without
// a session: browsers fetch the manifest without credentials and the worker before any login.
const PUBLIC_PREFIXES = [
  "/login",
  "/p/",
  "/healthz",
  "/api/",
  "/favicon",
  "/manifest.webmanifest",
  "/sw.js",
  "/offline.html",
  "/icons/",
];

const isDev = process.env.NODE_ENV !== "production";
const hstsEnabled = ["1", "true", "yes"].includes((process.env.HSTS_ENABLED || "").toLowerCase());

function pageCsp(nonce: string): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${isDev ? " 'unsafe-eval'" : ""}`,
    // recharts and motion write inline style attributes.
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    // 'strict-dynamic' ignores 'self' for scripts, so the service worker needs its own source.
    "worker-src 'self'",
    "manifest-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

const API_CSP = "default-src 'none'; frame-ancestors 'none'";

function applyHeaders(res: NextResponse, csp: string) {
  res.headers.set("Content-Security-Policy", csp);
  res.headers.set("X-Content-Type-Options", "nosniff");
  // Public share links carry a secret token in the URL: never leak it.
  res.headers.set("Referrer-Policy", "no-referrer");
  res.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  res.headers.set("Cross-Origin-Opener-Policy", "same-origin");
  if (hstsEnabled) res.headers.set("Strict-Transport-Security", "max-age=31536000");
  return res;
}

export function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl;

  if (pathname.startsWith("/api/")) {
    return applyHeaders(NextResponse.next(), API_CSP);
  }

  const nonce = btoa(crypto.randomUUID());
  const csp = pageCsp(nonce);

  const isPublic = PUBLIC_PREFIXES.some((p) => pathname === p || pathname.startsWith(p));
  const hasSession = SESSION_COOKIES.some((n) => !!req.cookies.get(n)?.value);

  if (!isPublic && !hasSession) {
    const url = new URL("/login", req.url);
    if (pathname !== "/") url.searchParams.set("next", pathname + req.nextUrl.search);
    return applyHeaders(NextResponse.redirect(url), csp);
  }

  // Next reads the nonce from the request's CSP header and stamps it onto its
  // own scripts during server rendering.
  const requestHeaders = new Headers(req.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);
  return applyHeaders(NextResponse.next({ request: { headers: requestHeaders } }), csp);
}

export const config = {
  matcher: [
    {
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
