#!/usr/bin/env python3
"""Mac-side control helper for the OpenClaw Raspberry Pi satellite."""
import argparse
import json
import sys
import os
import urllib.request
from pathlib import Path

DEFAULT_BASE = os.environ.get("PI_BASE", "http://raspberrypi.local:8765")


def request(base, method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    p = argparse.ArgumentParser(description="Control OpenClaw Pi satellite")
    p.add_argument("--base", default=DEFAULT_BASE)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("health")
    sub.add_parser("devices")
    speak = sub.add_parser("speak")
    speak.add_argument("text")
    speak.add_argument("--speed", type=int, default=165)
    rec = sub.add_parser("record")
    rec.add_argument("--duration", type=int, default=5)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--timeout-ms", type=int, default=1000)
    args = p.parse_args()

    if args.cmd == "health":
        res = request(args.base, "GET", "/health")
    elif args.cmd == "devices":
        res = request(args.base, "GET", "/devices")
    elif args.cmd == "speak":
        res = request(args.base, "POST", "/speak", {"text": args.text, "speed": args.speed})
    elif args.cmd == "record":
        res = request(args.base, "POST", "/record", {"duration": args.duration})
    elif args.cmd == "snapshot":
        res = request(args.base, "POST", "/snapshot", {"timeout_ms": args.timeout_ms})
    else:
        raise SystemExit(2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
