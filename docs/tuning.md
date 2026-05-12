# Tuning guide

## Wake word

Start conservative:

```bash
WAKE_THRESHOLD=0.55 WAKE_PATIENCE=2 ./mac/natural_wake_loop.py --once
```

If wake misses often, lower the threshold gradually. If false wakes happen, raise threshold or patience.

## VAD end-of-speech

The main knobs are:

- `--min-capture` — minimum recording time after wake
- `--silence` — trailing silence before stopping
- `--vad` — WebRTC VAD aggressiveness, 0 least aggressive, 3 most aggressive

Good starting point:

```bash
./mac/natural_wake_loop.py --min-capture 0.6 --silence 0.35 --vad 2
```

If commands are cut off, increase `--silence` to `0.5` or reduce `--vad`.
If the assistant feels sluggish after you stop talking, reduce `--silence` carefully.

## STT latency

Use `whisper-server` when possible. Launching `whisper-cli` per turn reloads the model and costs noticeable latency.

```bash
./mac/winston-whisper-service.sh start
```

Then check natural-loop logs for `transcribe`. A healthy tuned setup may be around `0.1–0.3s` for short commands.

## TTS latency

The bridge streams ElevenLabs MP3 to local `ffmpeg`, decodes to raw PCM, then pipes to Pi `aplay`. This avoids full-file conversion and `ffplay` buffering.

If audio is too loud or quiet:

```bash
export TTS_GAIN=0.35  # quieter
export TTS_GAIN=0.60  # louder
```

Also check the Pi speaker sink volume with PipeWire/PulseAudio tools if applicable.

## Practical advice

- Place the mic away from the speaker to reduce echo.
- Keep replies short for voice UX.
- Prefer a stable LAN connection over Wi-Fi if possible.
- Do not expose the Pi HTTP service to the internet.
