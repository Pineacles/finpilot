# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# uv 0.11.27
FROM ghcr.io/astral-sh/uv@sha256:4d01caf3b22dfd11003455e2e68153da08c4ee1fa54fdbd166c6282d22693419 AS uv

FROM ${PYTHON_IMAGE} AS builder

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependencies only: cached until pyproject.toml or uv.lock change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra ai --no-install-project

FROM ${PYTHON_IMAGE} AS runtime

# Pull in Debian security fixes published after the pinned base image was built. Tradeoff: the
# result depends on the package archive at build time, so two builds of one commit can differ
# slightly; the digest pin plus weekly Dependabot bumps keep that window small.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
# Only what runs: no tests, no tooling config, no caches (see .dockerignore).
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY --chmod=0755 docker/entrypoint.sh /app/docker/entrypoint.sh

# Non-root user with a fixed uid. The classifier model dir is created with app ownership: a
# named volume mounted at /data/models inherits it on first creation, so the user can write
# models. Everything else is read-only at runtime (compose sets read_only plus a /tmp tmpfs).
RUN addgroup --system --gid 10001 appgroup \
    && adduser --system --uid 10001 --ingroup appgroup --no-create-home appuser \
    && mkdir -p /data/models && chown -R appuser:appgroup /data

USER appuser

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CLASSIFIER_MODEL_DIR=/data/models

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]

CMD ["/app/docker/entrypoint.sh"]
