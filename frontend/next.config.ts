import type { NextConfig } from "next";

// Security headers and the CSP are set per request in src/proxy.ts (the nonce
// changes on every response and HSTS_ENABLED is read at runtime).
const nextConfig: NextConfig = {
  poweredByHeader: false,
};

export default nextConfig;
