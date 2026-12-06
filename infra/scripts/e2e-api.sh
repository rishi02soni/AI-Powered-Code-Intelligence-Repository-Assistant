#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../../backend"
export DATA_DIR
DATA_DIR="$(mktemp -d)"
export DATABASE_URL="sqlite:///$DATA_DIR/codeatlas.db"
export ENVIRONMENT=test DEMO_ENABLED=true AI_PROVIDER=local EMBEDDING_PROVIDER=local

cleanup() {
  if [[ -n "${worker_pid:-}" ]]; then kill "$worker_pid" 2>/dev/null || true; fi
  if [[ -n "${api_pid:-}" ]]; then kill "$api_pid" 2>/dev/null || true; fi
  wait 2>/dev/null || true
  rm -rf -- "$DATA_DIR"
}
trap cleanup EXIT
trap 'exit 0' INT TERM

.venv/bin/alembic upgrade head
.venv/bin/python -m app.workers.run &
worker_pid=$!
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8110 &
api_pid=$!
wait "$api_pid"
