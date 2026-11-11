import type { NextConfig } from "next";

// Security headers and the CSP are set per request in src/proxy.ts (the nonce
// changes on every response and HSTS_ENABLED is read at runtime).
// output "standalone" makes the Docker image run `node server.js` with only the files it needs.
// proxy.ts is bundled into it and runs per request, so the nonce and HSTS_ENABLED keep working.
const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
};

export default nextConfig;
