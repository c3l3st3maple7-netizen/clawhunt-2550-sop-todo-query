#!/bin/sh
# QA gate: real PostgreSQL 16 → schema reset → Alembic migration → ruff → mypy → pytest.
# Starts the bundled cluster only when a PostgreSQL 16 installation is available
# (PG_BIN or pg_ctl on PATH); otherwise it uses the already-running DATABASE_URL.
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
if [ -n "${PG_BIN:-}" ] || command -v pg_ctl >/dev/null 2>&1; then
  sh scripts/pg_start.sh
  trap 'sh scripts/pg_stop.sh >/dev/null 2>&1 || true' EXIT INT TERM
fi
if [ -f scripts/env.sh ]; then
  . ./scripts/env.sh
fi
export DATABASE_URL="${DATABASE_URL:-$PIC_TEST_DSN}"
"$PY" - <<'PY'
import os

from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL"], future=True)
with engine.begin() as conn:
    conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
    conn.execute(text("CREATE SCHEMA public"))
engine.dispose()
print("schema reset")
PY
"$PY" -m alembic upgrade head
"$PY" -m ruff check --force-exclude sop tests scripts
"$PY" -m mypy
"$PY" -m pytest "$@"
