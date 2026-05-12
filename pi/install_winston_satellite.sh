#!/usr/bin/env bash
set -euo pipefail
BASE="$HOME/winston-satellite"
mkdir -p "$BASE" "$BASE/logs" "$BASE/snapshots" "$BASE/bin" "$HOME/.config/systemd/user"
if [ -f "$BASE/satellite.py" ]; then cp "$BASE/satellite.py" "$BASE/satellite.py.bak.$(date +%Y%m%d-%H%M%S)"; fi
cat > "$BASE/satellite.py" <<'PY'
#!/usr/bin/env python3
"""OpenClaw Raspberry Pi satellite.

Small LAN HTTP service for the assistant's Pi body: health, device inventory,
camera snapshots, microphone recordings, and speaker playback. The Mac mini
stays the assistant brain; this service is the Pi's ears/eyes/mouth.
"""
import json
import math
import os
import subprocess
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(os.environ.get("SATELLITE_BASE", str(Path.home() / "winston-satellite")))
SNAPSHOTS = BASE / "snapshots"
LOGS = BASE / "logs"
AUDIO_DEVICE = os.environ.get("AUDIO_DEVICE", "default")
MIC_DEVICE = os.environ.get("MIC_DEVICE", "plughw:CARD=seeed2micvoicec,DEV=0")
HOST = os.environ.get("SATELLITE_HOST", "0.0.0.0")
PORT = int(os.environ.get("SATELLITE_PORT", "8765"))
TOKEN = os.environ.get("SATELLITE_TOKEN", "")


def run(cmd, timeout=30):
    started = time.time()
    proc = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
    return {
        "cmd": cmd,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "elapsed_ms": round((time.time() - started) * 1000),
    }


def wav_stats(path: Path):
    if not path.exists():
        return {"exists": False}
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            rate = wf.getframerate()
            frames = wf.getnframes()
            width = wf.getsampwidth()
            raw = wf.readframes(frames)
        if width != 2 or not raw:
            return {"exists": True, "bytes": path.stat().st_size, "channels": channels, "rate": rate, "frames": frames}
        samples = [int.from_bytes(raw[i:i+2], "little", signed=True) for i in range(0, len(raw), 2)]
        rms = math.sqrt(sum(s*s for s in samples) / max(1, len(samples)))
        peak = max(abs(s) for s in samples) if samples else 0
        return {
            "exists": True,
            "bytes": path.stat().st_size,
            "channels": channels,
            "rate": rate,
            "frames": frames,
            "duration_sec": round(frames / rate, 3) if rate else None,
            "rms": round(rms, 2),
            "peak": peak,
            "rms_dbfs": round(20 * math.log10(max(rms, 1) / 32768), 1),
            "peak_dbfs": round(20 * math.log10(max(peak, 1) / 32768), 1),
        }
    except Exception as e:
        return {"exists": True, "error": str(e), "bytes": path.stat().st_size}


class Handler(BaseHTTPRequestHandler):
    server_version = "OpenClawPiSatellite/0.2"

    def _auth_ok(self):
        if not TOKEN:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {TOKEN}"

    def _json(self, status, payload):
        data = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def log_message(self, fmt, *args):
        LOGS.mkdir(parents=True, exist_ok=True)
        with (LOGS / "access.log").open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {self.client_address[0]} {fmt % args}\n")

    def do_GET(self):
        if not self._auth_ok():
            self._json(401, {"ok": False, "error": "unauthorized"}); return
        path = urlparse(self.path).path
        if path in ("/", "/health"):
            self._json(200, {
                "ok": True,
                "name": "openclaw-pi-satellite",
                "version": "0.2",
                "host": HOST,
                "port": PORT,
                "base": str(BASE),
                "audio_device": AUDIO_DEVICE,
                "mic_device": MIC_DEVICE,
                "auth_enabled": bool(TOKEN),
                "time": time.time(),
            }); return
        if path == "/devices":
            self._json(200, {"ok": True, "recording": run(["arecord", "-L"], 10), "playback": run(["aplay", "-L"], 10)}); return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            self._json(401, {"ok": False, "error": "unauthorized"}); return
        try:
            payload = self._body()
        except Exception as e:
            self._json(400, {"ok": False, "error": f"invalid json: {e}"}); return
        path = urlparse(self.path).path
        if path in ("/speak", "/say"):
            text = str(payload.get("text", "")).strip()
            if not text:
                self._json(400, {"ok": False, "error": "missing text"}); return
            wav = BASE / "last_speech.wav"
            speed = str(payload.get("speed", 165))
            gen = run(["espeak", "-w", str(wav), "-s", speed, text], 45)
            if gen["returncode"] != 0:
                self._json(500, {"ok": False, "stage": "espeak", "result": gen}); return
            device = str(payload.get("device", AUDIO_DEVICE))
            play = run(["aplay", "-D", device, str(wav)], 45)
            self._json(200 if play["returncode"] == 0 else 500, {"ok": play["returncode"] == 0, "text": text, "device": device, "wav": str(wav), "play": play}); return
        if path == "/snapshot":
            SNAPSHOTS.mkdir(parents=True, exist_ok=True)
            out = SNAPSHOTS / f"snapshot-{int(time.time())}.jpg"
            cmd = ["rpicam-still", "-n", "-t", str(payload.get("timeout_ms", 1000)), "-o", str(out)]
            result = run(cmd, 25)
            self._json(200 if result["returncode"] == 0 else 500, {"ok": result["returncode"] == 0, "path": str(out), "bytes": out.stat().st_size if out.exists() else 0, "result": result}); return
        if path == "/record":
            duration = max(1, min(int(payload.get("duration", 5)), 60))
            out = BASE / "last_recording.wav"
            device = str(payload.get("device", MIC_DEVICE))
            rate = str(payload.get("rate", 16000))
            cmd = ["arecord", "-D", device, "-r", rate, "-c", "1", "-f", "S16_LE", "-t", "wav", "-d", str(duration), str(out)]
            result = run(cmd, duration + 15)
            stats = wav_stats(out)
            self._json(200 if result["returncode"] == 0 else 500, {"ok": result["returncode"] == 0, "path": str(out), "device": device, "result": result, "audio": stats}); return
        self._json(404, {"ok": False, "error": "not found"})


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    print(f"OpenClaw satellite v0.2 listening on http://{HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

if __name__ == "__main__":
    main()
PY
chmod +x "$BASE/satellite.py"
cat > "$BASE/start.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
cd "$HOME/winston-satellite"
: "${AUDIO_DEVICE:=default}"
: "${MIC_DEVICE:=plughw:CARD=seeed2micvoicec,DEV=0}"
: "${SATELLITE_HOST:=0.0.0.0}"
: "${SATELLITE_PORT:=8765}"
export AUDIO_DEVICE MIC_DEVICE SATELLITE_HOST SATELLITE_PORT
exec python3 satellite.py
SH
chmod +x "$BASE/start.sh"
cat > "$BASE/smoke_test.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
BASE_URL="${1:-http://127.0.0.1:8765}"
echo "== health =="; curl -sS "$BASE_URL/health" | python3 -m json.tool
echo "== record =="; curl -sS -X POST "$BASE_URL/record" -H 'Content-Type: application/json' -d '{"duration":2}' | python3 -m json.tool
echo "== snapshot =="; curl -sS -X POST "$BASE_URL/snapshot" -H 'Content-Type: application/json' -d '{"timeout_ms":1000}' | python3 -m json.tool
echo "== speak =="; curl -sS -X POST "$BASE_URL/speak" -H 'Content-Type: application/json' -d '{"text":"OpenClaw satellite smoke test complete, sir.","speed":165}' | python3 -m json.tool
SH
chmod +x "$BASE/smoke_test.sh"
cat > "$BASE/README.md" <<'MD'
# OpenClaw Pi Satellite

Clean Raspberry Pi sidecar for OpenClaw. The Pi is **not** the LLM brain; it is the local body:

- ears: ReSpeaker mic capture via ALSA `arecord`
- eyes: Camera Module 3 snapshots via `rpicam-still`
- mouth: speaker playback via `espeak` + `aplay`
- control: small LAN HTTP API on port `8765`

## API

- `GET /health`
- `GET /devices`
- `POST /record` `{ "duration": 5 }`
- `POST /snapshot` `{ "timeout_ms": 1000 }`
- `POST /speak` `{ "text": "...", "speed": 165 }`

## Run

```bash
~/winston-satellite/start.sh
```

## Smoke test

```bash
~/winston-satellite/smoke_test.sh
```

## Notes

Default mic is `plughw:CARD=seeed2micvoicec,DEV=0`. Default playback is `default`.
If the ReSpeaker becomes unreliable, switch to a USB mic array and update `MIC_DEVICE`.
MD
cat > "$HOME/.config/systemd/user/winston-satellite.service" <<'UNIT'
[Unit]
Description=OpenClaw Raspberry Pi Satellite
After=network-online.target sound.target

[Service]
Type=simple
WorkingDirectory=%h/winston-satellite
ExecStart=%h/winston-satellite/start.sh
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
pkill -f "$BASE/satellite.py" 2>/dev/null || true
systemctl --user enable --now winston-satellite.service
sleep 1
systemctl --user --no-pager status winston-satellite.service
