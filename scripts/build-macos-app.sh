#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_DIR="${1:-$ROOT/PPJ myClub MCP.app}"
MACOS_DIR="$APP_DIR/Contents/MacOS"
mkdir -p "$MACOS_DIR"

cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>launch</string>
  <key>CFBundleIdentifier</key>
  <string>fi.ppj.myclub-mcp</string>
  <key>CFBundleName</key>
  <string>PPJ myClub MCP</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleVersion</key>
  <string>1.0</string>
  <key>LSUIElement</key>
  <true/>
</dict>
</plist>
PLIST

cat > "$MACOS_DIR/launch" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"
LOG_DIR="\$HOME/Library/Application Support/myclub-mcp"
mkdir -p "\$LOG_DIR"
LOG_FILE="\$LOG_DIR/server.log"

if curl -fsS "http://127.0.0.1:8765/health" >/dev/null 2>&1; then
  open "http://127.0.0.1:8765/account"
  exit 0
fi

nohup "$ROOT/scripts/start-local.sh" --enable-writes >>"\$LOG_FILE" 2>&1 &
PID=\$!
for _ in \$(seq 1 60); do
  if curl -fsS "http://127.0.0.1:8765/health" >/dev/null 2>&1; then
    exit 0
  fi
  if ! kill -0 "\$PID" 2>/dev/null; then
    osascript -e 'display alert "PPJ myClub MCP could not start" message "Check ~/Library/Application Support/myclub-mcp/server.log for details." as critical'
    exit 1
  fi
  sleep 1
done
osascript -e 'display alert "PPJ myClub MCP" message "Server is still starting (first-time setup downloads Chromium). Check ~/Library/Application Support/myclub-mcp/server.log." as informational'
EOF

chmod +x "$MACOS_DIR/launch"
echo "Built $APP_DIR"
