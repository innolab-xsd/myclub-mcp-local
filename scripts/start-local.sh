#!/usr/bin/env bash
set -euo pipefail
TASK_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

pick_python() {
  if [[ -n "${MYCLUB_PYTHON:-}" ]]; then
    command -v "$MYCLUB_PYTHON" >/dev/null || { echo "MYCLUB_PYTHON=$MYCLUB_PYTHON not found." >&2; exit 1; }
    echo "$MYCLUB_PYTHON"
    return
  fi
  for candidate in python3.15 python3.14 python3.13 python3.12 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        echo "$candidate"
        return
      fi
    fi
  done
  echo "Install Python 3.12+ or set MYCLUB_PYTHON to its executable." >&2
  exit 1
}

TASK_VENV="$TASK_ROOT/.venv"
if [[ ! -x "$TASK_VENV/bin/python" ]]; then
  TASK_PYTHON="$(pick_python)"
  "$TASK_PYTHON" -m venv "$TASK_VENV"
fi
if [[ ! -f "$TASK_VENV/.myclub-setup-ready" ]]; then
  "$TASK_VENV/bin/python" -m pip install -e "$TASK_ROOT[test]"
  "$TASK_VENV/bin/python" -m playwright install chromium
  touch "$TASK_VENV/.myclub-setup-ready"
fi
exec "$TASK_VENV/bin/python" -m myclub_mcp.local "$@"
