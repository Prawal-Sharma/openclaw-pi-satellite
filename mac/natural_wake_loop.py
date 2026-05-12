#!/usr/bin/env python3
"""Natural OpenClaw Pi satellite loop.

Supports saying "<wake word>, <command>" in one breath by asking the Pi to run
a real wake detector and command capture in a single local microphone stream.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time
import urllib.request
from typing import Any

import winston_bridge as bridge

HERE = pathlib.Path(__file__).resolve().parent
_wake_word = re.escape(bridge.ASSISTANT_NAME.lower())
WAKE_PREFIX_RE = re.compile(rf"^\s*(?:hey|hi|hello|okay|ok|yo)?[\s,]*(?:{_wake_word}|winston|winson|winstone|winston's)[\s,;:\-.!?]*", re.I)


def strip_wake_prefix(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    for _ in range(2):
        new = WAKE_PREFIX_RE.sub("", cleaned).strip()
        if new == cleaned:
            break
        cleaned = new
    return cleaned.strip(" ,.!?:;-\n\t")


def cleanup_stale_pi_audio() -> None:
    # Clear abandoned wake/capture processes that may be holding the ReSpeaker mic.
    subprocess.run(
        ["ssh", bridge.PI_SSH, "pkill -f 'real_wake_detector.py|real_wake_capture.py' || true"],
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=10,
    )


def run_pi_capture(args: argparse.Namespace, *, skip_wake: bool = False) -> dict:
    cleanup_stale_pi_audio()
    remote_cmd = (
        f"cd {os.environ.get('REMOTE_DIR', '~/winston-satellite')}; . .venv-wake/bin/activate; "
        f"./real_wake_capture.py --model-name {bridge.ASSISTANT_NAME!r} --threshold {args.threshold} --patience {args.patience} "
        f"--min-capture {args.min_capture} --max-capture {args.max_capture} "
        f"--silence {args.silence} --vad {args.vad} --emit-audio-base64"
    )
    if skip_wake:
        remote_cmd += f" --skip-wake --start-timeout {args.fallback_start_timeout}"
    if args.debug:
        remote_cmd += " --debug"
    proc = subprocess.run(["ssh", bridge.PI_SSH, remote_cmd], text=True, capture_output=True, timeout=args.timeout)
    events = []
    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    captured = next((e for e in reversed(events) if e.get("event") == "captured"), None)
    if proc.returncode != 0 or not captured:
        raise RuntimeError(json.dumps({"returncode": proc.returncode, "events": events, "stderr": proc.stderr[-1000:]}, indent=2))
    return {"events": events, "captured": captured}


def ask_assistant_with_history(command: str, history: list[dict[str, str]]) -> str:
    token = bridge.load_gateway_token()
    messages: list[dict[str, str]] = [
        {
            "role": "system",
            "content": (
                f"You are {bridge.ASSISTANT_NAME}, the user's existing OpenClaw assistant, speaking through a Raspberry Pi satellite. "
                "You are not a new chatbot. Never say you just came online or ask who you are. "
                "Maintain the assistant's established style and address the user naturally. "
                "Voice latency matters: answer in one short sentence by default, under 25 words unless the user explicitly asks for detail. "
                "Avoid markdown, lists, preambles, emojis, and long explanations. "
                "Use recent spoken context for follow-ups. If a request needs broader main-agent memory, say you can check the main context rather than inventing."
            ),
        }
    ]
    messages.extend(history[-4:])
    messages.append({"role": "user", "content": command})
    model_target = os.environ.get("OPENCLAW_MODEL", os.environ.get("WINSTON_OPENCLAW_MODEL", "openclaw/main"))
    user = os.environ.get("OPENCLAW_USER", os.environ.get("WINSTON_OPENCLAW_USER", "openclaw-pi-satellite"))
    payload: dict[str, Any] = {"model": model_target, "user": user, "stream": True, "max_tokens": 45, "messages": messages}
    req = urllib.request.Request(
        bridge.OPENCLAW_BASE.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    parts: list[str] = []
    with urllib.request.urlopen(req, timeout=180) as resp:
        while True:
            line = resp.readline()
            if not line:
                break
            s = line.decode("utf-8", "ignore").strip()
            if not s.startswith("data: "):
                continue
            if s == "data: [DONE]":
                break
            try:
                chunk = json.loads(s[6:])
                delta = chunk.get("choices", [{}])[0].get("delta", {})
                if delta.get("content"):
                    parts.append(delta["content"])
            except Exception:
                continue
    return "".join(parts).strip()


def decode_and_transcribe_capture(cap: dict, timings: dict[str, float], prefix: str = "") -> tuple[pathlib.Path, str]:
    remote_path = cap["captured"].get("path")
    with tempfile.NamedTemporaryFile(prefix="winston-natural-", suffix=".wav", delete=False) as f:
        local_audio = pathlib.Path(f.name)
    t = time.monotonic()
    if cap["captured"].get("audio_b64"):
        local_audio.write_bytes(base64.b64decode(cap["captured"].pop("audio_b64")))
        timings[prefix + "audio_inline_decode"] = round(time.monotonic() - t, 3)
    else:
        bridge.scp_from_pi(remote_path, local_audio)
        timings[prefix + "scp_audio"] = round(time.monotonic() - t, 3)
    t = time.monotonic()
    transcript = bridge.transcribe(local_audio)
    timings[prefix + "transcribe"] = round(time.monotonic() - t, 3)
    return local_audio, transcript


def handle_once(args: argparse.Namespace, history: list[dict[str, str]]) -> dict:
    timings: dict[str, float] = {}
    t0 = time.monotonic()
    cap = run_pi_capture(args)
    timings["wake_capture"] = round(time.monotonic() - t0, 3)
    local_audio, transcript = decode_and_transcribe_capture(cap, timings)
    command = strip_wake_prefix(transcript)
    result = {
        "capture": cap["captured"],
        "local_audio": str(local_audio),
        "transcript": transcript,
        "command": command,
        "timings": timings,
    }
    if not command:
        # If the user only said the wake word, prompt, then use smart VAD capture
        # rather than the old fixed 8-second recording.
        t = time.monotonic()
        result["prompt_speak"] = bridge.speak("Yes, sir?")
        timings["prompt_tts_and_play"] = round(time.monotonic() - t, 3)
        t = time.monotonic()
        follow_cap = run_pi_capture(args, skip_wake=True)
        timings["fallback_vad_capture"] = round(time.monotonic() - t, 3)
        follow_audio, follow_transcript = decode_and_transcribe_capture(follow_cap, timings, prefix="fallback_")
        command = strip_wake_prefix(follow_transcript)
        result["fallback"] = {
            "capture": follow_cap["captured"],
            "local_audio": str(follow_audio),
            "transcript": follow_transcript,
            "command": command,
        }
        if not command:
            result["response"] = "I did not catch that, sir."
            if not args.no_speak:
                t = time.monotonic()
                result["speak"] = bridge.speak(result["response"])
                timings["tts_and_play"] = round(time.monotonic() - t, 3)
            return result
    t = time.monotonic()
    response = ask_assistant_with_history(command, history)
    timings["llm"] = round(time.monotonic() - t, 3)
    result["response"] = response
    if not args.no_speak:
        t = time.monotonic()
        result["speak"] = bridge.speak(response)
        timings["tts_and_play"] = round(time.monotonic() - t, 3)
    timings["total_after_capture_started"] = round(sum(timings.values()), 3)
    history.append({"role": "user", "content": command})
    history.append({"role": "assistant", "content": bridge.clean_for_speech(response)})
    del history[:-4]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run OpenClaw Pi natural wake + end-of-speech loop")
    parser.add_argument("--once", action="store_true", help="Run one interaction then exit")
    parser.add_argument("--threshold", type=float, default=0.55)
    parser.add_argument("--patience", type=int, default=2)
    parser.add_argument("--min-capture", type=float, default=0.6)
    parser.add_argument("--max-capture", type=float, default=10.0)
    parser.add_argument("--silence", type=float, default=0.35)
    parser.add_argument("--vad", type=int, default=2, choices=[0, 1, 2, 3])
    parser.add_argument("--fallback-duration", type=int, default=8, help="Deprecated fixed-record fallback duration")
    parser.add_argument("--fallback-start-timeout", type=float, default=6.0, help="Seconds to wait for speech after the Yes sir prompt")
    parser.add_argument("--cooldown", type=float, default=0.6)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--no-speak", action="store_true")
    args = parser.parse_args()

    history: list[dict[str, str]] = []
    print(json.dumps({"event": "natural-loop-start", "once": args.once, "threshold": args.threshold, "patience": args.patience}), flush=True)
    while True:
        print(json.dumps({"event": "listening", "mode": "natural-wake"}), flush=True)
        try:
            result = handle_once(args, history)
            print(json.dumps({"event": "turn-complete", "result": result, "history_turns": len(history) // 2}, indent=2), flush=True)
        except Exception as exc:
            print(json.dumps({"event": "error", "error": str(exc)}), flush=True)
            if args.once:
                return 1
            time.sleep(2)
        if args.once:
            return 0
        time.sleep(args.cooldown)


if __name__ == "__main__":
    raise SystemExit(main())
