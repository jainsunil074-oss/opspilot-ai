#!/bin/sh
# Backend container entrypoint: optional migrations, then the API server bound to 0.0.0.0:$PORT.
set -eu

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  attempt=1
  until alembic upgrade head; do
    if [ "$attempt" -ge 10 ]; then
      echo "Database migrations failed after $attempt attempts" >&2
      exit 1
    fi
    echo "Migration attempt $attempt failed; retrying in 3s..." >&2
    attempt=$((attempt + 1))
    sleep 3
  done
fi

if [ "$#" -gt 0 ]; then
  exec "$@"
fi

# Single worker: analysis runs as in-process background tasks (see docs/architecture.md).
exec uvicorn backend.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
  --timeout-graceful-shutdown 20
