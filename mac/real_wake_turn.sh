#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PI_SSH="${PI_SSH:-pi@raspberrypi.local}"
REMOTE_DIR="${REMOTE_DIR:-~/winston-satellite}"
WAKE_WORD="${WAKE_WORD:-Winston}"
THRESHOLD="${WAKE_THRESHOLD:-${WINSTON_WAKE_THRESHOLD:-0.55}}"
PATIENCE="${WAKE_PATIENCE:-${WINSTON_WAKE_PATIENCE:-2}}"
DURATION="${1:-8}"

echo "Listening for real $WAKE_WORD wake word..." >&2
ssh "$PI_SSH" "cd $REMOTE_DIR; . .venv-wake/bin/activate; ./real_wake_detector.py --once --threshold '$THRESHOLD' --patience '$PATIENCE' --model-name '$WAKE_WORD'"
"$DIR/winston_bridge.py" --speak-only "Yes, sir?"
sleep 0.3
"$DIR/winston_bridge.py" --duration "$DURATION"
