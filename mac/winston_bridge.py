#!/usr/bin/env python3
"""Host-side bridge for the OpenClaw Raspberry Pi satellite.

Flow:
  Pi record -> fetch WAV -> local Whisper transcription -> OpenClaw chat -> Pi speak

Also supports --text for testing the assistant-to-Pi speakback half without recording.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import uuid
import urllib.request
from typing import Any

ASSISTANT_NAME = os.environ.get("ASSISTANT_NAME", os.environ.get("WAKE_WORD", "Winston"))
PI_BASE = os.environ.get("PI_BASE", os.environ.get("WINSTON_PI_BASE", "http://raspberrypi.local:8765"))
PI_SSH = os.environ.get("PI_SSH", os.environ.get("WINSTON_PI_SSH", "pi@raspberrypi.local"))
OPENCLAW_BASE = os.environ.get("OPENCLAW_BASE", "http://127.0.0.1:18789/v1")
OPENCLAW_CONFIG = pathlib.Path(os.environ.get("OPENCLAW_CONFIG", str(pathlib.Path.home() / ".openclaw/openclaw.json")))
TRANSCRIBE = pathlib.Path(os.environ.get("TRANSCRIBE_HELPER", str(pathlib.Path.home() / ".openclaw/bin/transcribe-whisper-local")))
WHISPER_SERVER_URL = os.environ.get("WHISPER_SERVER_URL", os.environ.get("WINSTON_WHISPER_SERVER_URL", "http://127.0.0.1:18799/inference"))
SESSION_USER = os.environ.get("OPENCLAW_USER", "openclaw-pi-satellite")
MAC_VOICE = os.environ.get("MAC_VOICE", os.environ.get("WINSTON_MAC_VOICE", "Daniel"))
MAC_RATE = os.environ.get("MAC_RATE", os.environ.get("WINSTON_MAC_RATE", "185"))
MAC_GAIN = os.environ.get("TTS_GAIN", os.environ.get("WINSTON_MAC_GAIN", "0.45"))
STREAM_TTS = os.environ.get("STREAM_TTS", os.environ.get("WINSTON_STREAM_TTS", "1")).lower() not in {"0", "false", "no", "off"}
BARGE_IN = os.environ.get("BARGE_IN", os.environ.get("WINSTON_BARGE_IN", "0")).lower() not in {"0", "false", "no", "off"}
BARGE_THRESHOLD = os.environ.get("BARGE_THRESHOLD", os.environ.get("WINSTON_BARGE_THRESHOLD", "0.20"))
BARGE_PATIENCE = os.environ.get("BARGE_PATIENCE", os.environ.get("WINSTON_BARGE_PATIENCE", "1"))


def load_gateway_token() -> str:
    token = os.environ.get("OPENCLAW_GATEWAY_TOKEN")
    if token:
        return token
    cfg = json.loads(OPENCLAW_CONFIG.read_text())
    return cfg.get("gateway", {}).get("auth", {}).get("token", "")


def load_config() -> dict[str, Any]:
    return json.loads(OPENCLAW_CONFIG.read_text())


def http_json(method: str, url: str, payload: dict[str, Any] | None = None, token: str | None = None, timeout: int = 120) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def pi_post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    return http_json("POST", PI_BASE.rstrip("/") + path, payload, timeout=120)


def pi_get(path: str) -> dict[str, Any]:
    return http_json("GET", PI_BASE.rstrip("/") + path, timeout=30)


def scp_from_pi(remote_path: str, local_path: pathlib.Path) -> None:
    subprocess.run(["scp", "-q", f"{PI_SSH}:{remote_path}", str(local_path)], check=True)


def scp_to_pi(local_path: pathlib.Path, remote_path: str) -> None:
    subprocess.run(["scp", "-q", str(local_path), f"{PI_SSH}:{remote_path}"], check=True)


def _clean_transcript(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if text in {"[BLANK_AUDIO]", ""}:
        return ""
    return text


def transcribe_via_server(audio_path: pathlib.Path) -> str:
    boundary = "----WebKitFormBoundary" + uuid.uuid4().hex
    audio = audio_path.read_bytes()
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'.encode(),
        b"Content-Type: audio/wav\r\n\r\n",
        audio,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ])
    req = urllib.request.Request(
        WHISPER_SERVER_URL,
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(body)), "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    try:
        payload = json.loads(raw)
        return _clean_transcript(str(payload.get("text", "")))
    except json.JSONDecodeError:
        return _clean_transcript(raw)


def transcribe(audio_path: pathlib.Path) -> str:
    if WHISPER_SERVER_URL:
        try:
            return transcribe_via_server(audio_path)
        except Exception as exc:
            print(json.dumps({"event": "whisper-server-fallback", "error": str(exc)}), file=sys.stderr, flush=True)
    if not TRANSCRIBE.exists():
        raise RuntimeError(f"Missing transcription helper: {TRANSCRIBE}")
    proc = subprocess.run([str(TRANSCRIBE), str(audio_path)], text=True, capture_output=True, timeout=180, check=True)
    return _clean_transcript(proc.stdout)


def ask_assistant(text: str) -> str:
    token = load_gateway_token()
    payload = {
        "model": os.environ.get("OPENCLAW_MODEL", "openclaw/main"),
        "user": SESSION_USER,
        "stream": False,
        "max_tokens": 140,
        "messages": [
            {
                "role": "user",
                "content": (
                    f"You are {ASSISTANT_NAME}, speaking out loud through a Raspberry Pi speaker. "
                    "Voice latency matters: answer in 1-2 short sentences by default, under 45 words unless asked for detail. "
                    "Avoid markdown, lists, and preambles.\n\n"
                    f"The user said: {text}"
                ),
            }
        ],
    }
    res = http_json("POST", OPENCLAW_BASE.rstrip("/") + "/chat/completions", payload, token=token, timeout=180)
    return res["choices"][0]["message"]["content"].strip()


def clean_for_speech(text: str) -> str:
    text = re.sub(r"\[\[tts:[^\]]*\]\]", "", text)
    text = text.replace("[[/tts:text]]", "").replace("[[tts:text]]", "")
    text = re.sub(r"\[\[[^\]]+\]\]", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def elevenlabs_config() -> tuple[dict[str, Any], str, str, str]:
    cfg = load_config().get("messages", {}).get("tts", {}).get("providers", {}).get("elevenlabs", {})
    api_key = cfg.get("apiKey") or os.environ.get("ELEVENLABS_API_KEY") or os.environ.get("XI_API_KEY")
    voice_id = cfg.get("voiceId")
    if not api_key or not voice_id:
        raise RuntimeError("ElevenLabs TTS is not configured")
    model_id = os.environ.get("WINSTON_ELEVEN_MODEL") or cfg.get("modelId") or cfg.get("model") or "eleven_multilingual_v2"
    return cfg, api_key, voice_id, model_id


def synthesize_elevenlabs(text: str, out_wav: pathlib.Path) -> dict[str, Any]:
    cfg, api_key, voice_id, model_id = elevenlabs_config()
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": cfg.get("voiceSettings", {}),
    }
    if cfg.get("languageCode"):
        payload["language_code"] = cfg["languageCode"]
    if cfg.get("applyTextNormalization"):
        payload["apply_text_normalization"] = cfg["applyTextNormalization"]

    # Lower bitrate/sample-rate reduces download and conversion work for Pi speaker playback.
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_22050_32"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
    )
    mp3 = out_wav.with_suffix(".mp3")
    started = time.monotonic()
    with urllib.request.urlopen(req, timeout=120) as resp:
        mp3.write_bytes(resp.read())
    synth_sec = time.monotonic() - started
    started = time.monotonic()
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(mp3), "-af", f"volume={MAC_GAIN}",
        "-ar", "22050", "-ac", "1", "-c:a", "pcm_s16le", str(out_wav),
    ], check=True, timeout=90)
    convert_sec = time.monotonic() - started
    return {"provider": "elevenlabs", "voiceId": voice_id, "modelId": model_id, "gain": MAC_GAIN, "synth_sec": round(synth_sec, 3), "convert_sec": round(convert_sec, 3), "streamed": False}


def stream_elevenlabs_to_pi(text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Stream ElevenLabs MP3 through local ffmpeg into raw PCM aplay on the Pi.

    ffplay is convenient but adds noticeable buffering. This path keeps the
    ElevenLabs streaming API, decodes on the Mac as chunks arrive, and pipes
    raw 22.05 kHz mono PCM to Pi aplay for lower startup latency.
    """
    cfg, api_key, voice_id, model_id = elevenlabs_config()
    payload: dict[str, Any] = {
        "text": text,
        "model_id": model_id,
        "voice_settings": cfg.get("voiceSettings", {}),
    }
    if cfg.get("languageCode"):
        payload["language_code"] = cfg["languageCode"]
    if cfg.get("applyTextNormalization"):
        payload["apply_text_normalization"] = cfg["applyTextNormalization"]
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream?output_format=mp3_22050_32"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
    )
    decoder = subprocess.Popen(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-i", "pipe:0",
            "-filter:a", f"volume={MAC_GAIN}",
            "-f", "s16le", "-ar", "22050", "-ac", "1", "pipe:1",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=False,
    )
    assert decoder.stdout is not None
    play = subprocess.Popen(
        ["ssh", PI_SSH, "aplay", "-q", "-D", "default", "-f", "S16_LE", "-r", "22050", "-c", "1", "-t", "raw"],
        stdin=decoder.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    )
    decoder.stdout.close()
    started = time.monotonic()
    first_byte_sec = None
    bytes_sent = 0
    error = None
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                if first_byte_sec is None:
                    first_byte_sec = time.monotonic() - started
                bytes_sent += len(chunk)
                try:
                    assert decoder.stdin is not None
                    decoder.stdin.write(chunk)
                    decoder.stdin.flush()
                except BrokenPipeError:
                    error = "audio decoder pipe closed early"
                    break
    finally:
        if decoder.stdin:
            try:
                decoder.stdin.close()
            except BrokenPipeError:
                pass
            decoder.stdin = None
    decoder_rc = decoder.wait(timeout=90)
    out_b, err_b = play.communicate(timeout=90)
    wall_sec = time.monotonic() - started
    voice_meta = {
        "provider": "elevenlabs",
        "voiceId": voice_id,
        "modelId": model_id,
        "gain": MAC_GAIN,
        "streamed": True,
        "first_byte_sec": round(first_byte_sec or wall_sec, 3),
        "bytes": bytes_sent,
    }
    play_meta = {
        "returncode": play.returncode if decoder_rc == 0 else decoder_rc,
        "stdout": out_b.decode("utf-8", "ignore"),
        "stderr": err_b.decode("utf-8", "ignore"),
        "interrupted": False,
        "streamed": True,
        "backend": "elevenlabs_stream_ffmpeg_aplay",
        "decoder_returncode": decoder_rc,
        "playback_wall_sec": round(wall_sec, 3),
        "error": error,
    }
    return voice_meta, play_meta


def play_remote_wav(remote: str) -> dict[str, Any]:
    """Play a WAV on the Pi, optionally allowing the wake word to interrupt playback."""
    if not BARGE_IN:
        play = subprocess.run(["ssh", PI_SSH, "aplay", "-D", "default", remote], text=True, capture_output=True, timeout=90)
        return {"returncode": play.returncode, "stdout": play.stdout, "stderr": play.stderr, "interrupted": False}

    # Start a wake detector during playback. If the user says the wake word, stop aplay.
    detector_cmd = (
        "cd ~/winston-satellite; . .venv-wake/bin/activate; "
        f"./real_wake_detector.py --once --threshold {BARGE_THRESHOLD} --patience {BARGE_PATIENCE}"
    )
    detector = subprocess.Popen(["ssh", PI_SSH, detector_cmd], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    play = subprocess.Popen(["ssh", PI_SSH, "aplay", "-D", "default", remote], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    interrupted = False
    try:
        while True:
            if play.poll() is not None:
                break
            if detector.poll() == 0:
                interrupted = True
                subprocess.run(["ssh", PI_SSH, "pkill -f 'aplay -D default' || true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                play.terminate()
                break
            time.sleep(0.05)
    finally:
        if detector.poll() is None:
            detector.terminate()
        try:
            out, err = play.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            play.kill()
            out, err = play.communicate(timeout=2)
        try:
            detector_out, detector_err = detector.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            detector.kill()
            detector_out, detector_err = detector.communicate(timeout=2)
    return {
        "returncode": play.returncode,
        "stdout": out,
        "stderr": err,
        "interrupted": interrupted,
        "barge_in": {"enabled": True, "threshold": BARGE_THRESHOLD, "patience": BARGE_PATIENCE, "detector_stdout": detector_out[-1000:], "detector_stderr": detector_err[-1000:]},
    }


def speak(text: str, speed: int = 165) -> dict[str, Any]:
    mode = os.environ.get("WINSTON_TTS_MODE", "elevenlabs")
    spoken = clean_for_speech(text)
    if len(spoken) > 900:
        spoken = spoken[:897].rsplit(" ", 1)[0] + "..."
    if mode == "pi":
        return pi_post("/speak", {"text": spoken, "speed": speed, "amplitude": 120})

    # Stream ElevenLabs audio directly to the Pi when possible. This avoids
    # waiting for full MP3 download, ffmpeg conversion, and SCP of a WAV file.
    if mode == "elevenlabs" and STREAM_TTS:
        voice_meta, play = stream_elevenlabs_to_pi(spoken)
        return {
            "ok": play.get("returncode") == 0,
            "mode": mode,
            "voice": voice_meta,
            "text": spoken,
            "play": play,
        }

    # Fallback: generate voice on the Mac, then play the WAV through the Pi.
    with tempfile.TemporaryDirectory(prefix="winston-mac-tts-") as d:
        wav = pathlib.Path(d) / "speech.wav"
        voice_meta: dict[str, Any]
        if mode == "elevenlabs":
            voice_meta = synthesize_elevenlabs(spoken, wav)
        else:
            aiff = pathlib.Path(d) / "speech.aiff"
            subprocess.run(["say", "-v", MAC_VOICE, "-r", MAC_RATE, "-o", str(aiff), spoken], check=True, timeout=90)
            subprocess.run([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(aiff), "-af", f"volume={MAC_GAIN}",
                "-ar", "22050", "-ac", "1", "-c:a", "pcm_s16le", str(wav),
            ], check=True, timeout=90)
            voice_meta = {"provider": "macos", "voice": MAC_VOICE, "rate": MAC_RATE, "gain": MAC_GAIN}
        remote = "/tmp/winston-mac-tts.wav"
        started = time.monotonic()
        scp_to_pi(wav, remote)
        scp_sec = time.monotonic() - started
        started = time.monotonic()
        play = play_remote_wav(remote)
        play["playback_wall_sec"] = round(time.monotonic() - started, 3)
        voice_meta["scp_sec"] = round(scp_sec, 3)
    return {
        "ok": play.get("returncode") == 0,
        "mode": mode,
        "voice": voice_meta,
        "text": spoken,
        "play": play,
    }


def run_once(duration: int, text_override: str | None, no_speak: bool, speed: int) -> dict[str, Any]:
    result: dict[str, Any] = {"pi": pi_get("/health")}
    if text_override:
        transcript = text_override.strip()
    else:
        rec = pi_post("/record", {"duration": duration})
        result["record"] = rec
        if not rec.get("ok"):
            raise RuntimeError(f"Pi recording failed: {json.dumps(rec, indent=2)}")
        with tempfile.NamedTemporaryFile(prefix="winston-pi-", suffix=".wav", delete=False) as f:
            local_audio = pathlib.Path(f.name)
        scp_from_pi(rec["path"], local_audio)
        result["local_audio"] = str(local_audio)
        transcript = transcribe(local_audio)
    result["transcript"] = transcript
    if not transcript:
        result["response"] = "I did not catch that, sir."
    else:
        result["response"] = ask_assistant(transcript)
    if not no_speak:
        result["speak"] = speak(result["response"], speed=speed)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one OpenClaw Pi satellite bridge turn")
    parser.add_argument("--duration", type=int, default=5, help="Recording duration when using Pi mic")
    parser.add_argument("--text", help="Skip recording/transcription and send this text to the assistant")
    parser.add_argument("--speak-only", help="Speak this exact text through the Pi, without asking the assistant")
    parser.add_argument("--no-speak", action="store_true", help="Do not speak the response on the Pi")
    parser.add_argument("--speed", type=int, default=165, help="Pi espeak speed")
    args = parser.parse_args()
    if args.speak_only:
        print(json.dumps({"speak": speak(args.speak_only, speed=args.speed)}, indent=2))
        return 0
    out = run_once(args.duration, args.text, args.no_speak, args.speed)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
