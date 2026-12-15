# syntax=docker/dockerfile:1
#
# Production image for the FastAPI API, the ARQ worker and the migration job.
# One image, three commands (see docs/DEPLOYMENT.md):
#   API (default): uvicorn on $PORT (8000 if unset)
#   worker:        arq app.tasks.worker.WorkerSettings
#   migrations:    alembic upgrade head
#
# Base images are pinned by digest and dependencies by uv.lock (--frozen), so a
# rebuild of the same commit installs the same bytes. No secrets are read at build
# time; all configuration is environment variables at run time.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- build: dependencies only
FROM ${PYTHON_IMAGE} AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Runtime dependencies only (no dev group), exactly as locked.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# ---------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE} AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    ENV=production \
    LOG_JSON=true \
    STORAGE_LOCAL_ROOT=/data/storage
WORKDIR /app

# Unprivileged user; the only writable path is the local-storage volume mount point.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/storage \
    && chown app:app /data/storage \
    && chmod 0700 /data/storage

# Only started by app.all_in_one (single free instance), bound to loopback.
RUN apt-get update \
    && apt-get install -y --no-install-recommends redis-server \
    && rm -rf /var/lib/apt/lists/*

# The virtualenv from the builder (no uv, no compilers, no caches in this stage).
COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
# Bytecode at build time: the runtime user cannot write it, and compiling on every start
# is slow on small instances.
RUN python -m compileall -q app migrations

USER app:app
EXPOSE 8000

# Liveness only: readiness (DB, schema, pgvector) is /api/v1/health/ready, which the
# platform's health check should use. The worker overrides this (see compose).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('PORT', '8000')}/api/v1/health/live\", timeout=4)"]

# `exec` makes uvicorn PID 1, so it receives SIGTERM directly: it stops accepting
# connections and lets in-flight requests finish (up to 20 s) before exiting.
# One process per container: scale with replicas (Prometheus metrics are per process).
# FORWARDED_ALLOW_IPS (read by uvicorn) decides whose X-Forwarded-For is trusted.
# RUN_ALL_IN_ONE=true starts app.all_in_one instead, for hosts where the command of a
# Docker service cannot be set (the Render CLI).
CMD ["sh", "-c", "[ \"${RUN_ALL_IN_ONE:-false}\" = true ] && exec python -m app.all_in_one; exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port \"${PORT:-8000}\" --proxy-headers --no-server-header --timeout-graceful-shutdown 20"]
