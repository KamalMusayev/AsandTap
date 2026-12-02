#!/usr/bin/env bash
# Start backend (8000) + frontend (5173) together; Ctrl+C stops both.
# Usage: scripts/dev.sh          normal login (username + password)
#        scripts/dev.sh --demo   LOCAL hackathon demo: role-picker login for the predefined demo accounts (loopback only)
cd "$(dirname "$0")/.." || exit 1
[ -d frontend/node_modules ] || (cd frontend && npm install)
.venv311/bin/python -m scripts.seed_demo_users --if-empty
if [ "$1" = "--demo" ]; then export DEMO_LOGIN_ENABLED=true; echo "DEMO MODE: role-picker login enabled (local, loopback clients only)"; fi
.venv311/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8000 &
BACK=$!
trap 'kill $BACK 2>/dev/null' EXIT INT TERM
echo "Backend  : http://127.0.0.1:8000/docs   (model loading takes a few seconds)"
echo "Frontend : http://127.0.0.1:5173"
cd frontend && npm run dev
