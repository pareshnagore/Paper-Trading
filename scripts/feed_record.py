"""Record live feed for a fixed set of keys and report gaps + session transitions.

  set UPSTOX_TOKEN=...   (never written to disk)
  python scripts/feed_record.py 300          # record 5 minutes

Writes raw frames to data/recordings/<UTC-stamp>.jsonl and prints a summary.
Read-only: subscribes to market data only, places no orders.
"""
import asyncio
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.feed.adapter import IndexEvent, QuoteEvent, StatusEvent  # noqa: E402
from app.feed.recorder import FrameRecorder  # noqa: E402
from app.feed.session import SessionState  # noqa: E402
from app.feed.freshness import is_current_session_quote  # noqa: E402
from app.feed.worker import FeedWorker  # noqa: E402

KEYS = [
    "NSE_EQ|INE002A01018",   # RELIANCE
    "NSE_EQ|INE467B01029",   # TCS
    "NSE_EQ|INE040A01034",   # HDFCBANK
    "NSE_EQ|INE090A01021",   # ICICIBANK
    "NSE_EQ|INE009A01021",   # INFY
    "NSE_EQ|INE154A01025",   # ITC
    "NSE_EQ|INE062A01020",   # SBIN
    "NSE_EQ|INE397D01024",   # BHARTIARTL
    "NSE_EQ|INE018A01030",   # LT
    "NSE_EQ|INE030A01027",   # HINDUNILVR
]
# Nifty benchmark parked: EOD closes are enough for the comparison (see docs/feed_findings.md).


async def main(seconds: int) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rec_path = ROOT / "data" / "recordings" / f"{stamp}.jsonl"
    recorder = FrameRecorder(rec_path)
    session = SessionState()
    counts = Counter()
    last_quote_ms = defaultdict(lambda: None)
    gaps = defaultdict(list)

    async def on_event(ev):
        if isinstance(ev, StatusEvent):
            counts["status"] += 1
            session.apply_status(ev.segment_status, ev.ts_ms)
        elif isinstance(ev, QuoteEvent):
            counts["quote"] += 1
            if not is_current_session_quote(ev.exchange_ts_ms, ev.receive_ts_ms):
                counts["stale_day_quote"] += 1  # reported only; raw recording keeps it
            k = ev.instrument_key
            if last_quote_ms[k] is not None:
                gaps[k].append(ev.receive_ts_ms - last_quote_ms[k])
            last_quote_ms[k] = ev.receive_ts_ms
        elif isinstance(ev, IndexEvent):
            counts["index"] += 1
            k = ev.instrument_key
            if last_quote_ms[k] is not None:
                gaps[k].append(ev.receive_ts_ms - last_quote_ms[k])
            last_quote_ms[k] = ev.receive_ts_ms

    w = FeedWorker(os.environ["UPSTOX_TOKEN"], on_event, recorder=recorder)
    await w.subscribe(KEYS)
    task = asyncio.create_task(w.run())
    t0 = time.monotonic()
    await asyncio.sleep(seconds)
    w.stop()
    await asyncio.wait_for(task, timeout=15)
    recorder.close()

    print(f"file: {rec_path}  frames={recorder.frames}  elapsed={time.monotonic()-t0:.0f}s")
    print("events:", dict(counts))
    print("session status changes:", session.history or "none (status frames only at connect)")
    print("per-instrument receive gap (ms):")
    for k in KEYS:
        g = sorted(gaps[k])
        if g:
            print(f"  {k:<22} n={len(g):<5} min={g[0]:<6} p50={int(statistics.median(g)):<6} "
                  f"p95={g[int(len(g)*0.95)-1]:<7} max={g[-1]}")
        else:
            print(f"  {k:<22} no updates")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)))
