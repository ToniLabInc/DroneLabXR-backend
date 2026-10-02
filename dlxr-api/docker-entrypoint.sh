#!/bin/sh
# Apply database migrations, then serve the API on API_INTERNAL_PORT.
set -eu
alembic upgrade head
exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port "$API_INTERNAL_PORT" \
    --log-level "$API_LOG_LEVEL" \
    --no-server-header
