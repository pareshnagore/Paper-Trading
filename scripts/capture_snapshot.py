"""Capture raw Upstox V3 feed frames in 'full' mode for a short window.

Usage (token passed via env, never written to disk):
  set UPSTOX_TOKEN=...   (cmd)  /  export UPSTOX_TOKEN=...  (bash)
  python scripts/capture_snapshot.py NSE_EQ|INE002A01018 15

Writes raw protobuf frames as JSON lines to data/raw/ for replay tests.
"""
import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

import requests
import websockets

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "docs"))
import MarketDataFeed_v3_pb2 as pb  # noqa: E402

AUTH_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"


def authorize(token: str) -> str:
    r = requests.get(
        AUTH_URL,
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
        timeout=20,
    )
    r.raise_for_status()
    return r.json()["data"]["authorized_redirect_uri"]


async def capture(keys: list[str], seconds: int, out: Path) -> int:
    token = os.environ["UPSTOX_TOKEN"]
    uri = authorize(token)
    frames = 0
    deadline = time.monotonic() + seconds
    async with websockets.connect(uri, ping_interval=20, max_size=None) as ws:
        sub = {
            "guid": "capture-1",
            "method": "sub",
            "data": {"instrumentKeys": keys, "mode": "full"},
        }
        await ws.send(json.dumps(sub).encode("utf-8"))
        with out.open("a", encoding="utf-8") as fh:
            while time.monotonic() < deadline:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.monotonic()))
                except asyncio.TimeoutError:
                    break
                fr = pb.FeedResponse()
                fr.ParseFromString(msg if isinstance(msg, bytes) else msg.encode())
                fh.write(json.dumps({
                    "recv_ns": time.time_ns(),
                    "raw_b64": base64.b64encode(msg if isinstance(msg, bytes) else msg.encode()).decode(),
                }) + "\n")
                frames += 1
    return frames


if __name__ == "__main__":
    key = sys.argv[1] if len(sys.argv) > 1 else "NSE_EQ|INE002A01018"
    secs = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    out_dir = ROOT / "data" / "raw"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"full_{key.replace('|', '_')}_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    n = asyncio.run(capture([key], secs, out))
    print(f"frames={n} file={out}")
