#!/usr/bin/env python3
"""Initialize the USB Vault metadata database.

Preferred path: apply Alembic migrations (``alembic upgrade head``).
Fallback: create missing tables directly from the SQLAlchemy models.

Usage:
    python scripts/init_db.py
    python scripts/init_db.py --create-only   # skip alembic
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"


def main() -> int:
    parser = argparse.ArgumentParser(description="Initialize the USB Vault database.")
    parser.add_argument(
        "--create-only",
        action="store_true",
        help="Create tables from models without running Alembic migrations.",
    )
    args = parser.parse_args()

    sys.path.insert(0, str(BACKEND))

    if not args.create_only:
        try:
            result = subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=REPO_ROOT,
                check=False,
            )
            if result.returncode == 0:
                print("Database migrated to head.")
                return 0
            print("Alembic failed; falling back to model create_all.", file=sys.stderr)
        except FileNotFoundError:
            print("Alembic not available; using model create_all.", file=sys.stderr)

    from app.database.session import init_db

    init_db()
    print("Database tables created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
