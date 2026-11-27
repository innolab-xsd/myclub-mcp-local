#!/usr/bin/env bash
set -euo pipefail
TASK_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TASK_PYTHON="${MYCLUB_PYTHON:-python3.12}"
TASK_VENV="$TASK_ROOT/.venv"
if [[ ! -x "$TASK_VENV/bin/python" ]]; then
  command -v "$TASK_PYTHON" >/dev/null || { echo "Install Python 3.12+ or set MYCLUB_PYTHON to its executable." >&2; exit 1; }
  "$TASK_PYTHON" -m venv "$TASK_VENV"
fi
if [[ ! -f "$TASK_VENV/.myclub-setup-ready" ]]; then
  "$TASK_VENV/bin/python" -m pip install -e "$TASK_ROOT[test]"
  "$TASK_VENV/bin/python" -m playwright install chromium
  touch "$TASK_VENV/.myclub-setup-ready"
fi
exec "$TASK_VENV/bin/python" -m myclub_mcp.local "$@"
