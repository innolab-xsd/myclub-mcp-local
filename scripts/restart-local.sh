#!/usr/bin/env bash
set -euo pipefail

PID_FILE="$HOME/Library/Application Support/myclub-mcp/server.pid"
if [[ -f "$PID_FILE" ]]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ -n "$PID" ]]; then
    kill "$PID" 2>/dev/null || true
  fi
fi
pkill -f "myclub_mcp\.local" 2>/dev/null || true

for _ in $(seq 1 20); do
  if ! curl -fsS "http://127.0.0.1:8765/health" >/dev/null 2>&1; then
    echo "Stopped local myclub-mcp. Click Refresh under MCP Servers (or start a new chat) to auto-start the updated server."
    exit 0
  fi
  sleep 0.25
done
echo "Warning: local myclub-mcp is still responding on 127.0.0.1:8765." >&2
exit 1
