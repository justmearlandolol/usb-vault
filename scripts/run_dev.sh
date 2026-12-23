#!/usr/bin/env bash
# USB Vault — local development server (Linux Mint / macOS / WSL)
# Binds to 127.0.0.1 only, as required by the security model.
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

echo "USB Vault → http://${HOST}:${PORT}"
exec "$PY" -m uvicorn app.main:app --app-dir backend --host "$HOST" --port "$PORT"
