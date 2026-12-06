#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."
root_dir=$PWD
export DEMO_ENABLED="${DEMO_ENABLED:-false}"
export VITE_DEMO_ENABLED="$DEMO_ENABLED"
export UV_CACHE_DIR="${UV_CACHE_DIR:-$root_dir/work/uv-cache}"

uv sync --locked --project backend
npm --prefix frontend ci --no-audit --no-fund

cd "$root_dir/backend"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8100 &
api_pid=$!
.venv/bin/python -m app.workers.run &
worker_pid=$!
trap 'kill "$api_pid" "$worker_pid" 2>/dev/null || true' EXIT

cd "$root_dir/frontend"
npm run dev
