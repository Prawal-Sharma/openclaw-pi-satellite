#!/usr/bin/env bash
set -euo pipefail
DURATION="${1:-7}"
DIR="$(cd "$(dirname "$0")" && pwd)"
"$DIR/winston_bridge.py" --speak-only "I am listening now, sir."
sleep 0.5
"$DIR/winston_bridge.py" --duration "$DURATION"
