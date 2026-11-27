#!/usr/bin/env bash
set -euo pipefail
TASK_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ ! -x "$TASK_ROOT/.venv/bin/python" ]]; then
  echo "Run scripts/start-local.sh first to set up the virtual environment." >&2
  exit 1
fi
exec "$TASK_ROOT/.venv/bin/python" -m myclub_mcp.local --opencode "$@"
