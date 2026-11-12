# syntax=docker/dockerfile:1
ARG NODE_IMAGE=node:22-alpine@sha256:8af05ed9012b24a9205075889b231b65b47f8cc299f3034de2b8a864780ee07f

FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM ${NODE_IMAGE} AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM ${NODE_IMAGE} AS runner
WORKDIR /app

# Runtime configuration (API_URL, TRUST_PROXY_HEADERS, HSTS_ENABLED) is read per request,
# not baked in at build time, so the same image works behind any proxy setup.
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

# The standalone output carries its own pruned node_modules and server.js: no source, no
# devDependencies. Static assets and public/ are not part of it and are copied next to it.
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
# Stamps the TCP peer address on every request (x-fp-peer), see peer-stamp.cjs.
COPY --chown=node:node peer-stamp.cjs ./peer-stamp.cjs
ENV NODE_OPTIONS=--require=/app/peer-stamp.cjs

# Next writes its runtime cache here; compose mounts a tmpfs on it for a read-only root.
RUN mkdir -p /app/.next/cache && chown node:node /app/.next/cache

USER node

EXPOSE 3000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD ["wget", "-qO-", "http://127.0.0.1:3000/healthz"]

CMD ["node", "server.js"]
