#!/bin/sh
# Container entrypoint: apply database migrations, then run the API as PID 1 (exec) so
# SIGTERM reaches uvicorn and the container stops cleanly.
#
# Exactly ONE worker: the login rate limiter and the background jobs live in process memory,
# so a second worker would double the limits and run every job twice.
#
# --no-proxy-headers: the app reads CF-Connecting-IP / X-Forwarded-For itself, and only when
# TRUST_PROXY_HEADERS=true (core/client_ip.py). uvicorn must not rewrite the client address first.
set -eu

alembic upgrade head

exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers 1 \
    --no-proxy-headers \
    --no-server-header \
    --timeout-graceful-shutdown 20
