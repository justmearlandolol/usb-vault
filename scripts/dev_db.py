#!/usr/bin/env python3
"""Development-only helper: start a bundled PostgreSQL server.

Use this when you do not have a system PostgreSQL instance (it relies on the
``pgserver`` package from requirements-dev.txt). Production/README setups use
a regular PostgreSQL server instead.

Starts PostgreSQL on a local unix socket (Windows: local TCP port), creates
the ``usbvault`` database if missing, and prints the DATABASE_URL to export.

Usage:
    python scripts/dev_db.py            # start and keep running
    python scripts/dev_db.py --stop     # stop the server started earlier
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PGDATA = REPO_ROOT / ".pgdata"
PIDFILE = REPO_ROOT / ".pgdata" / "dev_db.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop", action="store_true", help="stop the dev database")
    args = parser.parse_args()

    try:
        import pgserver
    except ImportError:
        print(
            "pgserver is not installed. Run:\n"
            "  pip install -r backend/requirements-dev.txt",
            file=sys.stderr,
        )
        return 1

    if args.stop:
        try:
            pgserver.pg_ctl(["-w", "stop"], pgdata=PGDATA)
            print("Dev database stopped.")
        except Exception as exc:  # noqa: BLE001
            print(f"could not stop: {exc}", file=sys.stderr)
            return 1
        PIDFILE.unlink(missing_ok=True)
        return 0

    PGDATA.mkdir(exist_ok=True)
    # cleanup_mode=None keeps the postgres daemon running after this script exits
    server = pgserver.get_server(PGDATA, cleanup_mode=None)
    uri = server.get_uri()
    # pgserver runs as the current user; ensure the usbvault database exists
    import psycopg

    with psycopg.connect(uri, autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = 'usbvault'"
        ).fetchone()
        if not exists:
            conn.execute("CREATE DATABASE usbvault")

    # socket URI looks like: postgresql://postgres:@/postgres?host=/path/.pgdata
    base, _, query = uri.partition("?")
    db_url = f"{base.rsplit('/', 1)[0]}/usbvault"
    if query:
        db_url = f"{db_url}?{query}"

    PIDFILE.write_text(json.dumps({"uri": uri}))
    print("Dev PostgreSQL is running.")
    print(f"DATABASE_URL={db_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
