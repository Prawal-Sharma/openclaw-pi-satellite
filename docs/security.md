# Security and privacy

This project is designed for a trusted local network.

## Do

- Keep the Pi service LAN-only.
- Use SSH keys.
- Set `SATELLITE_TOKEN` if other machines share your network.
- Keep OpenClaw Gateway bound to localhost unless you understand the risks.
- Keep `.env`, logs, audio captures, snapshots, and assistant memory out of git.

## Do not

- Expose port `8765` directly to the public internet.
- Commit OpenClaw tokens, ElevenLabs keys, private IP addresses, personal memory files, or chat logs.
- Assume wake-word detection is authentication. It is just UX.

## Before publishing your fork

Run:

```bash
grep -RInE 'OPENCLAW_GATEWAY_TOKEN=|ELEVENLABS_API_KEY=|XI_API_KEY=|apiKey|password|secret|192\.168\.|10\.|172\.16\.' .
```

Review any results manually before pushing.
