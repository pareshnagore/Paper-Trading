"""Replay check: parse a recording through the feed adapter and verify determinism.

  python scripts/replay_check.py data/recordings/<file>.jsonl

Read-only. No token, no network. Checks:
  1. Two independent passes over the file produce an identical event stream (digest).
  2. Parse errors: none expected.
  3. Sanity: no crossed books, prices on the 0.05 tick grid, receive times non-decreasing.
  4. Summary: event counts, status transitions, receive-gap distribution per key.
"""
import hashlib
import statistics
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.feed.adapter import QuoteEvent, StatusEvent, IndexEvent, parse_frame  # noqa: E402
from app.feed.recorder import read_frames  # noqa: E402

TICK = Decimal("0.05")
IST = timezone(timedelta(hours=5, minutes=30))


def _ist(ms):
    return datetime.fromtimestamp(ms / 1000, IST).strftime("%H:%M:%S")


def one_pass(path):
    """Return (digest, events, parse_errors, frames)."""
    h = hashlib.sha256()
    events = []
    errors = 0
    frames = 0
    for raw, recv_ms in read_frames(path):
        frames += 1
        try:
            evs = parse_frame(raw, recv_ms)
        except Exception:
            errors += 1
            continue
        for ev in evs:
            events.append(ev)
            h.update(repr(ev).encode("utf-8"))
    return h.hexdigest(), events, errors, frames


def main(path):
    path = Path(path)
    d1, events, err1, frames = one_pass(path)
    d2, _, err2, _ = one_pass(path)

    print(f"file: {path.name}")
    print(f"frames read: {frames}")
    print(f"parse errors: pass1={err1} pass2={err2}")
    print(f"determinism: {'IDENTICAL' if d1 == d2 else 'DIFFERENT'} ({d1[:16]} / {d2[:16]})")

    kinds = Counter(type(e).__name__ for e in events)
    print(f"events: {dict(kinds)}")

    quotes = [e for e in events if isinstance(e, QuoteEvent)]
    crossed_q = [q for q in quotes
                 if q.snapshot.bids and q.snapshot.asks
                 and q.snapshot.bids[0].price >= q.snapshot.asks[0].price]
    onesided_q = [q for q in quotes if not q.snapshot.bids or not q.snapshot.asks]
    crossed = len(crossed_q)
    empty_book = len(onesided_q)
    off_tick = sum(1 for q in quotes
                   for lvl in q.snapshot.bids + q.snapshot.asks
                   if (lvl.price / TICK) % 1 != 0)
    print(f"sanity: crossed={crossed} off_tick_levels={off_tick} one_sided_or_empty={empty_book}")
    for label, qs in (("crossed", crossed_q), ("one-sided", onesided_q)):
        if qs:
            ts = sorted(q.receive_ts_ms for q in qs)
            print(f"  {label}: IST {_ist(ts[0])} to {_ist(ts[-1])}, keys={len({q.instrument_key for q in qs})}")

    # Receive-time order (file order should be non-decreasing)
    recv = [e.receive_ts_ms for e in quotes]
    backwards = sum(1 for a, b in zip(recv, recv[1:]) if b < a)
    print(f"receive time backwards steps (quotes): {backwards}")

    # Status transitions
    statuses = [e for e in events if isinstance(e, StatusEvent)]
    print("status frames:")
    last = None
    for s in statuses:
        val = s.segment_status.get("NSE_EQ")
        if val != last:
            print(f"  ts={s.ts_ms} NSE_EQ={val}")
            last = val
    if not statuses:
        print("  none in this recording")

    # Per-key receive gaps (quiet-stock heartbeat input)
    by_key = defaultdict(list)
    for q in quotes:
        by_key[q.instrument_key].append(q.receive_ts_ms)
    print("per-key quote count and receive gap (s): count, median, p99, max")
    for key, ts in sorted(by_key.items()):
        ts.sort()
        gaps = [(b - a) / 1000 for a, b in zip(ts, ts[1:])]
        if not gaps:
            print(f"  {key}: {len(ts)} quotes")
            continue
        gaps_sorted = sorted(gaps)
        p99 = gaps_sorted[int(0.99 * (len(gaps_sorted) - 1))]
        print(f"  {key}: {len(ts)}, {statistics.median(gaps):.2f}, {p99:.2f}, {max(gaps):.2f}")

    ok = d1 == d2 and err1 == 0 and crossed == 0 and off_tick == 0
    print(f"RESULT: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
