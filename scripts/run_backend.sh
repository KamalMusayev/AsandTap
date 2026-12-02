#!/usr/bin/env bash
# Start the local API (reuses .venv311).  Usage: scripts/run_backend.sh [port]
cd "$(dirname "$0")/.." || exit 1
exec .venv311/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port "${1:-8000}"
