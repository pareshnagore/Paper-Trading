"""Live smoke test for FeedWorker. Read-only: subscribes, prints a summary, exits.

  set UPSTOX_TOKEN=...   (never written to disk)
  python scripts/feed_smoke.py NSE_EQ|INE002A01018 20
"""
import asyncio
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.feed.adapter import QuoteEvent, StatusEvent  # noqa: E402
from app.feed.worker import FeedWorker  # noqa: E402


async def main(key: str, seconds: int) -> int:
    counts = Counter()
    gaps = []
    last = [None]

    async def on_event(ev):
        if isinstance(ev, QuoteEvent):
            counts["quote"] += 1
            now = time.time_ns() // 1_000_000
            if last[0] is not None:
                gaps.append(now - last[0])
            last[0] = now
        elif isinstance(ev, StatusEvent):
            counts["status"] += 1

    w = FeedWorker(os.environ["UPSTOX_TOKEN"], on_event)
    await w.subscribe([key])
    task = asyncio.create_task(w.run())
    await asyncio.sleep(seconds)
    w.stop()
    await asyncio.wait_for(task, timeout=10)

    print(dict(counts))
    if gaps:
        gaps.sort()
        print(f"quote gap ms: min={gaps[0]} p50={gaps[len(gaps)//2]} max={gaps[-1]} n={len(gaps)}")
    return 0 if counts["quote"] > 0 else 1


if __name__ == "__main__":
    key = sys.argv[1] if len(sys.argv) > 1 else "NSE_EQ|INE002A01018"
    secs = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    raise SystemExit(asyncio.run(main(key, secs)))
