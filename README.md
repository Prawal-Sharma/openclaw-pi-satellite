# OpenClaw Pi Satellite

![OpenClaw Pi Satellite hero](assets/hero.png)

A Raspberry Pi voice-and-vision satellite for [OpenClaw](https://docs.openclaw.ai): wake word on the Pi, end-of-speech detection, local Whisper transcription on the host, main OpenClaw agent responses, and low-latency speech playback through the Pi speaker.

This project is meant to be a practical starting point for building a small “body” for your existing OpenClaw assistant — ears, eyes, and mouth on a Raspberry Pi; brain and context on your Mac/Linux host.

> Status: experimental but working. Expect to tune audio devices, wake thresholds, and TTS settings for your room and hardware.

## Features

- Real local wake-word detection with `openWakeWord` on the Raspberry Pi
- Natural one-breath commands: “Winston, what is two plus two?”
- Smart VAD end-of-speech capture using `webrtcvad`
- Follow-up mode: say only the wake word, hear “Yes, sir?”, then speak naturally until you stop
- Persistent `whisper-server` on the host for fast STT
- OpenClaw OpenAI-compatible `/v1/chat/completions` bridge
- Routes to your main OpenClaw assistant by default (`openclaw/main`)
- ElevenLabs/OpenClaw voice config support plus low-latency streamed playback
- Pi camera snapshot endpoint for future “what do you see?” flows
- macOS LaunchAgent helpers for the host-side listener and Whisper server

## Architecture

![Architecture diagram](assets/architecture.png)

```text
Raspberry Pi Satellite
  ├─ openWakeWord wake detection
  ├─ WebRTC VAD command capture
  ├─ Camera snapshots
  └─ Speaker playback
          │
          │ SSH / HTTP LAN bridge
          ▼
Host Mac/Linux Machine
  ├─ whisper-server STT
  ├─ OpenClaw Gateway /v1/chat/completions
  ├─ ElevenLabs or configured TTS
  └─ Streams PCM back to Pi speaker
          │
          ▼
Your main OpenClaw assistant
```

## Hardware tested

This was built with:

- Raspberry Pi 4
- Raspberry Pi Camera Module 3
- ReSpeaker 2-Mic HAT
- USB speaker
- Mac mini host running OpenClaw

Other microphones/speakers should work if ALSA can see them. The ReSpeaker device name is often different per setup, so expect to run `arecord -L` and update `MIC_DEVICE`.

## Repository layout

```text
mac/      Host-side bridge, natural wake loop, LaunchAgent scripts
pi/       Pi-side HTTP service installer, wake detector, VAD capture
assets/   README images
docs/     Extra notes and setup guidance
examples/ Example environment/config files
```

## Quick start

### 1. Prepare OpenClaw on the host

Enable the OpenAI-compatible chat endpoint in OpenClaw Gateway and make sure this works:

```bash
curl http://127.0.0.1:18789/v1/models \
  -H "Authorization: Bearer $OPENCLAW_GATEWAY_TOKEN"
```

Install host dependencies:

```bash
brew install gh ffmpeg whisper-cpp
```

Download a Whisper model, for example:

```bash
mkdir -p ~/.openclaw/models/whisper
curl -L -o ~/.openclaw/models/whisper/ggml-base.en.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
```

### 2. Install the Pi satellite service

Copy the Pi installer to your Raspberry Pi, then run it there:

```bash
scp pi/install_winston_satellite.sh pi@raspberrypi.local:/tmp/install_openclaw_pi_satellite.sh
ssh pi@raspberrypi.local 'bash /tmp/install_openclaw_pi_satellite.sh'
```

Smoke test from your host:

```bash
cd mac
./pi_control.py --base http://raspberrypi.local:8765 health
./pi_control.py --base http://raspberrypi.local:8765 devices
./pi_control.py --base http://raspberrypi.local:8765 record --duration 2
./pi_control.py --base http://raspberrypi.local:8765 snapshot
```

### 3. Install wake-word files on the Pi

Install `openWakeWord`, `webrtcvad`, feature models, and a `.tflite` wake-word model on the Pi. The code defaults to a model named `Winston.tflite` under:

```text
~/winston-satellite/wake-models/Winston.tflite
~/winston-satellite/wake-models/oww/melspectrogram.tflite
~/winston-satellite/wake-models/oww/embedding_model.tflite
```

You can use another wake word by setting:

```bash
export WAKE_WORD="YourWakeWord"
export WAKE_MODEL_PATH="/path/to/YourWakeWord.tflite"
```

Tip: community wake-word models exist, but quality varies. Calibrate in your own room and voice.

### 4. Configure the host bridge

Copy the example environment file:

```bash
cp .env.example .env
$EDITOR .env
source .env
```

Start the persistent Whisper server:

```bash
cd mac
./winston-whisper-service.sh start
```

Start the natural wake loop:

```bash
./winston-natural-service.sh start
```

Now say:

```text
Winston, what is two plus two?
```

Or:

```text
Winston
# wait for “Yes, sir?”
What is two plus two?
```

## Environment variables

See [`.env.example`](.env.example). Important ones:

- `ASSISTANT_NAME` / `WAKE_WORD` — default `Winston`
- `PI_BASE` — Pi HTTP service URL
- `PI_SSH` — SSH target for the Pi
- `OPENCLAW_BASE` — OpenClaw Gateway API base
- `OPENCLAW_MODEL` — default `openclaw/main`
- `OPENCLAW_GATEWAY_TOKEN` — Gateway auth token, if not read from OpenClaw config
- `WHISPER_SERVER_URL` — persistent STT endpoint
- `MIC_DEVICE` — Pi ALSA microphone device
- `TTS_GAIN` — host-side volume gain before streaming to Pi speaker

## Latency tips

The biggest wins in testing were:

1. Use a persistent `whisper-server` instead of launching `whisper-cli` per turn.
2. Inline captured audio back over the existing SSH process instead of doing a second SCP.
3. Stream TTS through `ffmpeg` into raw PCM `aplay` instead of using `ffplay`.
4. Keep spoken responses short; voice UX is not the place for essays.
5. Tune VAD silence carefully. Too low cuts users off; too high feels sluggish.

Typical tuned timings on the reference setup:

- STT: ~0.1–0.2s with persistent Whisper server
- TTS/playback for short replies: ~0.9–1.2s
- Main agent latency: usually the dominant remaining bottleneck

## Camera support

The Pi service exposes `POST /snapshot`, but the default voice loop does not yet automatically route “what do you see?” commands into a vision model. That is a good next feature: capture snapshot → send image to a vision-capable OpenClaw path → speak the answer.

## Security notes

- Keep the Pi service on your LAN. Do **not** expose port `8765` to the public internet.
- Prefer SSH keys over passwords.
- Set `SATELLITE_TOKEN` if you want bearer-token protection for the Pi HTTP API.
- Do not commit your OpenClaw token, ElevenLabs key, private IPs, logs, or personal assistant memory.

## Limitations

- macOS LaunchAgent scripts are included; Linux host service files are not yet polished.
- Barge-in is experimental and disabled by default in the cleaned project.
- Wake-word model quality depends heavily on the model, microphone, room, and threshold.
- The project currently assumes host-side OpenClaw/STT/TTS rather than doing everything on the Pi.

## Roadmap

- Vision command path: “what do you see?”
- Barge-in v2 with immediate follow-up capture
- Linux systemd service for host bridge
- Better installer for Pi wake-word dependencies
- WebSocket bridge to remove repeated SSH process startup
- Config-driven assistant profile instead of light code edits

## License

MIT
