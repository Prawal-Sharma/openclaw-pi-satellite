#!/usr/bin/env python3
"""Real openWakeWord detector for a configurable wake word on Raspberry Pi.

Runs locally on the Pi against an openWakeWord .tflite model.
No Whisper wake-word transcription aliases. No fake hotfix.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from openwakeword.model import Model

BASE = Path(os.environ.get("SATELLITE_HOME", str(Path.home() / "winston-satellite")))
MODEL_DIR = Path(os.environ.get("WAKE_MODEL_DIR", str(BASE / "wake-models")))
OWW_DIR = Path(os.environ.get("OWW_FEATURE_MODEL_DIR", str(MODEL_DIR / "oww")))
DEFAULT_MIC = os.environ.get("MIC_DEVICE", os.environ.get("WINSTON_MIC_DEVICE", "plughw:CARD=seeed2micvoicec,DEV=0"))


def emit(payload: dict):
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Listen for a real openWakeWord model")
    parser.add_argument("--threshold", type=float, default=0.50)
    parser.add_argument("--patience", type=int, default=2, help="Consecutive above-threshold frames needed")
    parser.add_argument("--debounce", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--mic", default=DEFAULT_MIC)
    parser.add_argument("--model-name", default=os.environ.get("WAKE_WORD", "Winston"), help="openWakeWord output key/model name")
    parser.add_argument("--model-path", default=os.environ.get("WAKE_MODEL_PATH"), help="Path to a .tflite wake model")
    args = parser.parse_args()

    model_path = Path(args.model_path) if args.model_path else MODEL_DIR / f"{args.model_name}.tflite"
    model = Model(
        wakeword_models=[str(model_path)],
        inference_framework="tflite",
        melspec_model_path=str(OWW_DIR / "melspectrogram.tflite"),
        embedding_model_path=str(OWW_DIR / "embedding_model.tflite"),
    )
    model_name = args.model_name
    emit({"event": "ready", "model": str(model_path), "threshold": args.threshold, "patience": args.patience, "mic": args.mic})

    # 80ms @ 16kHz = 1280 samples = 2560 bytes, the native openWakeWord frame size.
    cmd = ["arecord", "-q", "-D", args.mic, "-r", "16000", "-c", "1", "-f", "S16_LE", "-t", "raw"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def stop(*_):
        if proc.poll() is None:
            proc.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    above = 0
    last_detection = 0.0
    frames = 0
    try:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(2560)
            if len(raw) < 2560:
                emit({"event": "audio-ended", "bytes": len(raw)})
                return 1
            frames += 1
            audio = np.frombuffer(raw, dtype=np.int16)
            pred = model.predict(audio)
            score = float(pred.get(model_name, 0.0))
            if score >= args.threshold:
                above += 1
            else:
                above = 0
            if args.debug and (score >= args.threshold * 0.5 or frames % 25 == 0):
                emit({"event": "score", "frame": frames, "score": round(score, 4), "above": above})
            now = time.time()
            if above >= args.patience and now - last_detection >= args.debounce:
                last_detection = now
                emit({"event": "wake", "model": model_name, "score": round(score, 4), "frame": frames})
                above = 0
                if args.once:
                    return 0
    finally:
        if proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
