#!/usr/bin/env python3
"""Wake + command capture for an OpenClaw Pi satellite.

Listens locally for a real openWakeWord model, then records the user's utterance
into a WAV file until end-of-speech using WebRTC VAD. This enables:
  "<wake word>, what's the weather?"
without waiting for a separate prompt.
"""
from __future__ import annotations

import argparse
import base64
import collections
import json
import os
import signal
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np
import webrtcvad
from openwakeword.model import Model

BASE = Path(os.environ.get("SATELLITE_HOME", str(Path.home() / "winston-satellite")))
MODEL_DIR = Path(os.environ.get("WAKE_MODEL_DIR", str(BASE / "wake-models")))
OWW_DIR = Path(os.environ.get("OWW_FEATURE_MODEL_DIR", str(MODEL_DIR / "oww")))
DEFAULT_MIC = os.environ.get("MIC_DEVICE", os.environ.get("WINSTON_MIC_DEVICE", "plughw:CARD=seeed2micvoicec,DEV=0"))
RATE = 16000
SAMPLE_WIDTH = 2
FRAME_MS = 20
FRAME_BYTES = int(RATE * FRAME_MS / 1000) * SAMPLE_WIDTH  # 640 bytes
OWW_CHUNK_FRAMES = 4  # 80ms
OWW_CHUNK_BYTES = FRAME_BYTES * OWW_CHUNK_FRAMES


def emit(payload: dict):
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def wav_bytes(chunks: list[bytes]) -> bytes:
    import io
    raw = b"".join(chunks)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(RATE)
        wf.writeframes(raw)
    return buf.getvalue()


def write_wav(path: Path, chunks: list[bytes]) -> tuple[float, bytes]:
    data = wav_bytes(chunks)
    path.write_bytes(data)
    raw_len = sum(len(c) for c in chunks)
    return raw_len / (RATE * SAMPLE_WIDTH), data


def main() -> int:
    parser = argparse.ArgumentParser(description="Listen for a wake word, then capture command until silence")
    parser.add_argument("--threshold", type=float, default=0.55)
    parser.add_argument("--patience", type=int, default=2)
    parser.add_argument("--debounce", type=float, default=2.0)
    parser.add_argument("--mic", default=DEFAULT_MIC)
    parser.add_argument("--out", default=str(BASE / "last_wake_command.wav"))
    parser.add_argument("--preroll", type=float, default=1.0, help="Seconds of audio to keep before wake trigger")
    parser.add_argument("--min-capture", type=float, default=1.2, help="Minimum seconds to record after wake")
    parser.add_argument("--max-capture", type=float, default=12.0, help="Maximum seconds to record after wake")
    parser.add_argument("--silence", type=float, default=0.9, help="Stop after this much trailing silence")
    parser.add_argument("--vad", type=int, default=2, choices=[0, 1, 2, 3], help="WebRTC VAD aggressiveness")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--emit-audio-base64", action="store_true", help="Include captured WAV as base64 in the captured JSON event")
    parser.add_argument("--skip-wake", action="store_true", help="Capture the next utterance without waiting for the wake word")
    parser.add_argument("--start-timeout", type=float, default=8.0, help="Seconds to wait for speech in --skip-wake mode")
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
    vad = webrtcvad.Vad(args.vad)
    out_path = Path(args.out)

    cmd = ["arecord", "-q", "-D", args.mic, "-r", str(RATE), "-c", "1", "-f", "S16_LE", "-t", "raw"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def stop(*_):
        if proc.poll() is None:
            proc.terminate()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    emit({
        "event": "ready",
        "mode": "vad-capture" if args.skip_wake else "wake-capture",
        "model": str(model_path),
        "threshold": args.threshold,
        "patience": args.patience,
        "mic": args.mic,
        "out": str(out_path),
    })

    assert proc.stdout is not None
    preroll_chunks = collections.deque(maxlen=max(1, int(args.preroll / 0.08)))
    above = 0
    frames = 0
    last_detection = 0.0

    def finish_capture(captured: list[bytes], reason: str, score: float, speech_frames: int, silence_ms: int) -> None:
        duration, data = write_wav(out_path, captured)
        payload = {
            "event": "captured",
            "path": str(out_path),
            "duration_sec": round(duration, 2),
            "reason": reason,
            "wake_score": round(score, 4),
            "speech_frames": speech_frames,
            "trailing_silence_ms": silence_ms,
            "audio_bytes": len(data),
        }
        if args.emit_audio_base64:
            payload["audio_b64"] = base64.b64encode(data).decode("ascii")
        emit(payload)

    if args.skip_wake:
        start = time.time()
        captured: list[bytes] = []
        seen_speech = False
        capture_start: float | None = None
        silence_ms = 0
        speech_frames = 0
        total_20ms = 0
        while True:
            chunk = proc.stdout.read(OWW_CHUNK_BYTES)
            if len(chunk) < OWW_CHUNK_BYTES:
                emit({"event": "audio-ended", "bytes": len(chunk)})
                return 1
            preroll_chunks.append(chunk)
            chunk_speech = False
            for i in range(0, len(chunk), FRAME_BYTES):
                frame = chunk[i:i + FRAME_BYTES]
                if len(frame) != FRAME_BYTES:
                    continue
                total_20ms += 1
                if vad.is_speech(frame, RATE):
                    chunk_speech = True
                    speech_frames += 1
                    silence_ms = 0
                elif seen_speech:
                    silence_ms += FRAME_MS
            now = time.time()
            if chunk_speech and not seen_speech:
                seen_speech = True
                capture_start = now
                captured = list(preroll_chunks)
                emit({"event": "speech-start"})
            elif seen_speech:
                captured.append(chunk)
            if not seen_speech and now - start >= args.start_timeout:
                finish_capture(list(preroll_chunks), "no-speech-timeout", 0.0, speech_frames, silence_ms)
                return 0
            if seen_speech and capture_start is not None:
                elapsed = now - capture_start
                if elapsed >= args.max_capture:
                    finish_capture(captured, "max-capture", 0.0, speech_frames, silence_ms)
                    return 0
                if elapsed >= args.min_capture and silence_ms >= int(args.silence * 1000):
                    finish_capture(captured, "end-of-speech", 0.0, speech_frames, silence_ms)
                    return 0

    try:
        while True:
            chunk = proc.stdout.read(OWW_CHUNK_BYTES)
            if len(chunk) < OWW_CHUNK_BYTES:
                emit({"event": "audio-ended", "bytes": len(chunk)})
                return 1
            frames += 1
            preroll_chunks.append(chunk)
            audio = np.frombuffer(chunk, dtype=np.int16)
            score = float(model.predict(audio).get(args.model_name, 0.0))
            if score >= args.threshold:
                above += 1
            else:
                above = 0
            if args.debug and (score >= args.threshold * 0.5 or frames % 50 == 0):
                emit({"event": "score", "frame": frames, "score": round(score, 4), "above": above})
            now = time.time()
            if above >= args.patience and now - last_detection >= args.debounce:
                last_detection = now
                emit({"event": "wake", "score": round(score, 4), "frame": frames})
                captured = list(preroll_chunks)
                capture_start = time.time()
                silence_ms = 0
                speech_frames = 0
                total_20ms = 0

                while True:
                    chunk = proc.stdout.read(OWW_CHUNK_BYTES)
                    if len(chunk) < OWW_CHUNK_BYTES:
                        break
                    captured.append(chunk)
                    elapsed = time.time() - capture_start
                    for i in range(0, len(chunk), FRAME_BYTES):
                        frame = chunk[i:i + FRAME_BYTES]
                        if len(frame) != FRAME_BYTES:
                            continue
                        total_20ms += 1
                        is_speech = vad.is_speech(frame, RATE)
                        if is_speech:
                            speech_frames += 1
                            silence_ms = 0
                        else:
                            silence_ms += FRAME_MS
                    if args.debug and total_20ms % 25 == 0:
                        emit({"event": "capture", "elapsed": round(elapsed, 2), "silence_ms": silence_ms, "speech_frames": speech_frames})
                    if elapsed >= args.max_capture:
                        reason = "max-capture"
                        break
                    if elapsed >= args.min_capture and silence_ms >= int(args.silence * 1000):
                        reason = "end-of-speech"
                        break

                finish_capture(captured, reason, score, speech_frames, silence_ms)
                return 0
    finally:
        if proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
