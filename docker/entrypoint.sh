#!/bin/sh
set -eu

# Apply database migrations before serving. A migration failure exits non-zero
# so the container never starts against an inconsistent schema.
echo "[testpilot] applying database migrations..."
python -m alembic upgrade head
python -m alembic current

exec "$@"