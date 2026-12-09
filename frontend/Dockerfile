# syntax=docker/dockerfile:1
ARG NODE_IMAGE=node:22-alpine@sha256:9b3daf9d7e9859e656fbee474011092d9235b866b0f845f6da7134b799d05518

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

# Alpine fixes published after the pinned base image was built (build-time package index, see the
# digest pin and Dependabot). The app only runs `node server.js`, so the package managers bundled
# in the Node image (npm, npx, corepack, yarn) are removed: less attack surface and image size.
RUN apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules /usr/local/bin/npm /usr/local/bin/npx \
       /usr/local/bin/corepack /usr/local/bin/yarn /usr/local/bin/yarnpkg /opt/yarn-* \
       /root/.npm /root/.cache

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
