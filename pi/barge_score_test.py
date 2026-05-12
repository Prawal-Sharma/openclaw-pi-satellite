#!/usr/bin/env python3
"""Measure wake-word scores while audio is playing for barge-in tuning."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import time
from pathlib import Path

import numpy as np
from openwakeword.model import Model

BASE = Path(os.environ.get("SATELLITE_HOME", str(Path.home() / "winston-satellite")))
MODEL_DIR = Path(os.environ.get("WAKE_MODEL_DIR", str(BASE / "wake-models")))
OWW_DIR = Path(os.environ.get("OWW_FEATURE_MODEL_DIR", str(MODEL_DIR / "oww")))
MIC = os.environ.get("MIC_DEVICE", os.environ.get("WINSTON_MIC_DEVICE", "plughw:CARD=seeed2micvoicec,DEV=0"))


def emit(payload: dict):
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Score wake-word confidence for barge-in calibration")
    parser.add_argument("--seconds", type=float, default=12)
    parser.add_argument("--threshold", type=float, default=0.05)
    parser.add_argument("--mic", default=MIC)
    parser.add_argument("--model-name", default=os.environ.get("WAKE_WORD", "Winston"))
    parser.add_argument("--model-path", default=os.environ.get("WAKE_MODEL_PATH"))
    args = parser.parse_args()

    model_path = Path(args.model_path) if args.model_path else MODEL_DIR / f"{args.model_name}.tflite"
    model = Model(
        wakeword_models=[str(model_path)],
        inference_framework="tflite",
        melspec_model_path=str(OWW_DIR / "melspectrogram.tflite"),
        embedding_model_path=str(OWW_DIR / "embedding_model.tflite"),
    )
    proc = subprocess.Popen(
        ["arecord", "-q", "-D", args.mic, "-r", "16000", "-c", "1", "-f", "S16_LE", "-t", "raw"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    def stop(*_):
        if proc.poll() is None:
            proc.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    emit({"event": "ready", "threshold": args.threshold, "seconds": args.seconds, "model": str(model_path)})
    end = time.time() + args.seconds
    frame = 0
    max_score = 0.0
    assert proc.stdout
    try:
        while time.time() < end:
            raw = proc.stdout.read(2560)
            if len(raw) < 2560:
                break
            frame += 1
            score = float(model.predict(np.frombuffer(raw, dtype=np.int16)).get(args.model_name, 0.0))
            max_score = max(max_score, score)
            if score >= args.threshold:
                emit({"event": "score", "frame": frame, "score": round(score, 4)})
        emit({"event": "done", "max_score": round(max_score, 4), "frames": frame})
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
