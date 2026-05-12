#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PI_SSH="${PI_SSH:-pi@raspberrypi.local}"
REMOTE_DIR="${REMOTE_DIR:-~/winston-satellite}"
WAKE_WORD="${WAKE_WORD:-Winston}"
THRESHOLD="${WAKE_THRESHOLD:-${WINSTON_WAKE_THRESHOLD:-0.55}}"
PATIENCE="${WAKE_PATIENCE:-${WINSTON_WAKE_PATIENCE:-2}}"
DURATION="${COMMAND_DURATION:-${WINSTON_COMMAND_DURATION:-8}}"
COOLDOWN="${WAKE_COOLDOWN:-${WINSTON_WAKE_COOLDOWN:-0.8}}"

printf '%s real wake loop started. threshold=%s patience=%s duration=%ss\n' "$WAKE_WORD" "$THRESHOLD" "$PATIENCE" "$DURATION" >&2
while true; do
  echo "Listening for real $WAKE_WORD wake word..." >&2
  if ssh "$PI_SSH" "cd $REMOTE_DIR; . .venv-wake/bin/activate; ./real_wake_detector.py --once --threshold '$THRESHOLD' --patience '$PATIENCE' --model-name '$WAKE_WORD'"; then
    "$DIR/winston_bridge.py" --speak-only "Yes, sir?"
    sleep 0.3
    "$DIR/winston_bridge.py" --duration "$DURATION" || true
    sleep "$COOLDOWN"
  else
    echo "Wake detector exited unsuccessfully; retrying in 3s..." >&2
    sleep 3
  fi
done
