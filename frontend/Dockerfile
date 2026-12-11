# syntax=docker/dockerfile:1
#
# Production image for the Next.js frontend (standalone output).
#
# BACKEND_URL is a *build* argument: Next.js resolves `rewrites()` when it builds,
# so the URL the `/api/*` proxy forwards to is fixed in the image. It is a
# server-side value (never NEXT_PUBLIC_) and never reaches the browser bundle.
#   docker build --build-arg BACKEND_URL=http://backend:8000 -t apa-frontend .

ARG NODE_IMAGE=node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8

# ---------------------------------------------------------------- dependencies (exactly as locked)
FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

# ---------------------------------------------------------------- build
FROM ${NODE_IMAGE} AS builder
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1 NODE_ENV=production
COPY --from=deps /app/node_modules ./node_modules
COPY . .
ARG BACKEND_URL
RUN test -n "$BACKEND_URL" || (echo "BACKEND_URL build argument is required" >&2; exit 1)
RUN BACKEND_URL="$BACKEND_URL" npm run build

# ---------------------------------------------------------------- runtime
FROM ${NODE_IMAGE} AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
# The standalone server bundles only the modules it traced; no dev dependencies,
# no sources. Files are root-owned (read-only for the app) except the cache dir.
COPY --from=builder /app/public ./public
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
RUN mkdir -p .next/cache && chown node:node .next/cache

USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["node", "-e", "fetch(`http://127.0.0.1:${process.env.PORT}/`).then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
# node is PID 1 and receives SIGTERM directly; the Next.js server closes on it.
CMD ["node", "server.js"]
