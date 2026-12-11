#!/bin/sh
# Optional helper: start a throw-away PostgreSQL 16 cluster on TCP with SCRAM
# password auth. CI does not use this file (it uses the postgres:16.4 service).
# Set PG_BIN (and PG_LIB when the binaries are not on the loader path) to point
# at a PostgreSQL 16 installation; defaults to pg_ctl on PATH.
set -eu
cd "$(dirname "$0")/.."
BASE=${PG_BASE:-$PWD/.pgdata}
PG_BIN=${PG_BIN:-$(dirname "$(command -v pg_ctl)")}
PG_LIB=${PG_LIB:-}
PORT=${PG_PORT:-55432}
DB=${PG_DB:-qa_2550}
USER_=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-poc_local_pw}
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
mkdir -p "$BASE/sock"
if [ ! -s "$BASE/data/PG_VERSION" ]; then
  printf '%s' "$PASS" > "$BASE/pw"
  "$PG_BIN/initdb" -D "$BASE/data" -U "$USER_" --auth-host=scram-sha-256 \
    --auth-local=trust --pwfile="$BASE/pw" -E UTF8 --locale=C >"$BASE/initdb.log" 2>&1
fi
cat > "$BASE/data/pg_hba.conf" <<HBA
# local superuser access for provisioning, TCP requires SCRAM (password) auth
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
HBA
rm -f "$BASE/data/postmaster.pid"
"$PG_BIN/pg_ctl" -D "$BASE/data" -o "-p $PORT -k $BASE/sock -c listen_addresses=127.0.0.1 \
  -c fsync=off -c max_connections=100 -c password_encryption=scram-sha-256" \
  -l "$BASE/server.log" -w -t 60 start >/dev/null
"${PYTHON:-python3}" - "$BASE/sock" "$PORT" "$USER_" "$PASS" "$DB" <<'PY'
import sys

import psycopg
from psycopg import sql

sock, port, user, password, db = sys.argv[1:6]
with psycopg.connect(host=sock, port=port, user=user, dbname="postgres", autocommit=True) as conn:
    conn.execute(
        sql.SQL("ALTER USER {} PASSWORD {}").format(sql.Identifier(user), sql.Literal(password))
    )
    exists = conn.execute("select 1 from pg_database where datname = %s", (db,)).fetchone()
    if not exists:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(db))
        )
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password, dbname=db) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
