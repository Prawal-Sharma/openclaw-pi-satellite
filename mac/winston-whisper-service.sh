#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
LABEL="ai.openclaw.winston-whisper-server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$ROOT/logs"
WHISPER_SERVER="${WHISPER_SERVER:-/opt/homebrew/bin/whisper-server}"
MODEL="${WHISPER_CPP_MODEL:-$HOME/.openclaw/models/whisper/ggml-base.en.bin}"
HOST="${WINSTON_WHISPER_HOST:-127.0.0.1}"
PORT="${WINSTON_WHISPER_PORT:-18799}"
UID_NUM="$(id -u)"

ensure_plist() {
  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"
  cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$WHISPER_SERVER</string>
    <string>-m</string>
    <string>$MODEL</string>
    <string>--host</string>
    <string>$HOST</string>
    <string>--port</string>
    <string>$PORT</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$LOG_DIR</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/whisper-server.out.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/whisper-server.err.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
</dict>
</plist>
PLIST
}

bootout_if_loaded() {
  launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
}

case "${1:-status}" in
  install|start)
    ensure_plist
    launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
    launchctl enable "gui/$UID_NUM/$LABEL"
    launchctl kickstart -k "gui/$UID_NUM/$LABEL"
    echo "started $LABEL on $HOST:$PORT"
    ;;
  stop)
    bootout_if_loaded
    echo "stopped $LABEL"
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  status)
    echo "plist: $PLIST"
    launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | sed -n '1,80p' || echo "not loaded"
    echo "--- recent stdout ---"
    tail -n 30 "$LOG_DIR/whisper-server.out.log" 2>/dev/null || true
    echo "--- recent stderr ---"
    tail -n 30 "$LOG_DIR/whisper-server.err.log" 2>/dev/null || true
    ;;
  logs)
    tail -f "$LOG_DIR/whisper-server.out.log" "$LOG_DIR/whisper-server.err.log"
    ;;
  *)
    echo "usage: $0 {install|start|stop|restart|status|logs}" >&2
    exit 2
    ;;
esac
