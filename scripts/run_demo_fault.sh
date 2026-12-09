#!/usr/bin/env bash
set -eu

mode="${1:-}"

case "$mode" in
  none|errors|slow) ;;
  *)
    echo "Usage: bash scripts/run_demo_fault.sh {none|errors|slow}" >&2
    exit 2
    ;;
esac

cd "$(dirname "$0")/.."
export FAULT_MODE="$mode"
echo "Starting the demo app with FAULT_MODE=$FAULT_MODE"
exec python -m uvicorn demo_app.main:app --host 127.0.0.1 --port 8000