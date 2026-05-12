#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
LABEL="${LAUNCH_LABEL:-ai.openclaw.pi-satellite-natural}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$ROOT/logs"
PYTHON="$(command -v python3)"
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
    <string>$PYTHON</string>
    <string>$ROOT/natural_wake_loop.py</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$ROOT</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/natural-loop.out.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/natural-loop.err.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>WHISPER_CPP_MODEL</key>
    <string>$HOME/.openclaw/models/whisper/ggml-base.en.bin</string>
    <key>ASSISTANT_NAME</key>
    <string>${ASSISTANT_NAME:-Winston}</string>
    <key>WINSTON_ELEVEN_MODEL</key>
    <string>${WINSTON_ELEVEN_MODEL:-eleven_flash_v2_5}</string>
    <key>BARGE_IN</key>
    <string>${BARGE_IN:-0}</string>
  </dict>
</dict>
</plist>
PLIST
}

bootout_if_loaded() {
  launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
}

case "${1:-status}" in
  install)
    ensure_plist
    bootout_if_loaded
    launchctl bootstrap "gui/$UID_NUM" "$PLIST"
    launchctl enable "gui/$UID_NUM/$LABEL"
    launchctl kickstart -k "gui/$UID_NUM/$LABEL"
    echo "installed and started $LABEL"
    ;;
  start)
    ensure_plist
    launchctl bootstrap "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
    launchctl enable "gui/$UID_NUM/$LABEL"
    launchctl kickstart -k "gui/$UID_NUM/$LABEL"
    echo "started $LABEL"
    ;;
  stop)
    bootout_if_loaded
    ssh "${PI_SSH:-pi@raspberrypi.local}" "pkill -f 'real_wake_detector.py|real_wake_capture.py' || true" >/dev/null 2>&1 || true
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
    tail -n 40 "$LOG_DIR/natural-loop.out.log" 2>/dev/null || true
    echo "--- recent stderr ---"
    tail -n 20 "$LOG_DIR/natural-loop.err.log" 2>/dev/null || true
    ;;
  logs)
    tail -f "$LOG_DIR/natural-loop.out.log" "$LOG_DIR/natural-loop.err.log"
    ;;
  *)
    echo "usage: $0 {install|start|stop|restart|status|logs}" >&2
    exit 2
    ;;
esac
