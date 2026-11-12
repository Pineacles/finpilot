import type { NextConfig } from "next";

// The CSP (per-request nonce) and HSTS (HSTS_ENABLED is read at runtime) are set per request in
// src/proxy.ts. Requests that skip the proxy (router prefetches, see its matcher) still get the
// static headers below from this fallback; proxy.ts overrides them with the same values.
// output "standalone" makes the Docker image run `node server.js` with only the files it needs.
// proxy.ts is bundled into it and runs per request, so the nonce and HSTS_ENABLED keep working.
const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
          { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
        ],
      },
      {
        // The worker must always be revalidated so updates roll out.
        source: "/sw.js",
        headers: [
          { key: "Cache-Control", value: "no-cache, no-store, must-revalidate" },
        ],
      },
    ];
  },
};

export default nextConfig;
