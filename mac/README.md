# Host-side bridge

This directory contains the host/Mac side of OpenClaw Pi Satellite.

## Main scripts

- `winston_bridge.py` — one manual bridge turn and speech playback helpers.
- `natural_wake_loop.py` — continuous wake-word + VAD loop.
- `winston-whisper-service.sh` — macOS LaunchAgent wrapper for persistent `whisper-server`.
- `winston-natural-service.sh` — macOS LaunchAgent wrapper for the natural voice loop.
- `pi_control.py` — simple HTTP helper for Pi health/devices/record/snapshot/speak.

The script names still include `winston` because the original reference build used a Winston wake word. Set `ASSISTANT_NAME` / `WAKE_WORD` to customise the assistant profile.

See the root `README.md` for full setup instructions.
