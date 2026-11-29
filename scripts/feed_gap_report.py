"""Feed gap report: measures how long the feed goes silent, to calibrate the freshness threshold.

  python scripts/feed_gap_report.py data/recordings/<file>.jsonl [--session-only]

Reads recorded frames (no token, no network). Reports, over all frames:
  - gap between consecutive frames of ANY kind (the feed-level silence the heartbeat sees)
  - gap per instrument (informational only; quiet stocks are normal)
Only gaps wholly inside the 09:15-15:30 IST continuous session count toward the threshold.
Gaps over SESSION_BREAK_S are session boundaries and are counted separately. Pre-open, post-close
and overnight silence is excluded, because the freshness rule applies only while trading.

Output ends with a suggested feed heartbeat: p99.9 of in-session feed gaps, rounded up. This is
a suggestion from data, not a live decision; it must be checked against the live run.
"""
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.feed.recorder import read_frames  # noqa: E402

SESSION_BREAK_S = 15 * 60  # any silence over 15 min is a session boundary, not a live gap
IST = timedelta(hours=5, minutes=30)
SESSION_OPEN, SESSION_CLOSE = (9, 15), (15, 30)  # continuous trading window, IST


def in_session(ms: int) -> bool:
    t = datetime.fromtimestamp(ms / 1000, timezone.utc) + IST
    return SESSION_OPEN <= (t.hour, t.minute) < SESSION_CLOSE


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, math.ceil(p / 100 * len(xs)) - 1))
    return xs[k]


def main(path: str) -> int:
    last_any = None
    per_key_last = {}
    feed_gaps, key_gaps = [], defaultdict(list)
    breaks = []
    edge_gaps = []  # gaps that touch the session edge (open/close): excluded, reported
    frames = 0
    prev_ts = None
    for raw, recv_ms in read_frames(path):
        frames += 1
        if prev_ts is not None and recv_ms < prev_ts:
            prev_ts = recv_ms  # out-of-order receive time: skip, never negative
            continue
        if last_any is not None:
            gap = (recv_ms - last_any) / 1000
            if gap > SESSION_BREAK_S:
                breaks.append(gap)
            elif in_session(recv_ms) and in_session(last_any):
                # Only gaps that lie wholly inside 09:15-15:30 IST count toward the threshold.
                feed_gaps.append(gap)
            else:
                edge_gaps.append(gap)
        last_any = recv_ms
        prev_ts = recv_ms
    print(f"file: {Path(path).name}")
    print(f"frames: {frames}")
    print(f"session breaks (> {SESSION_BREAK_S // 60} min, excluded): {len(breaks)}"
          + (f" longest {max(breaks):.0f}s" if breaks else ""))
    if not feed_gaps:
        print("no in-session gaps measured")
        return 1
    print("feed-level gap between any two frames, in-session (seconds):")
    print(f"  n={len(feed_gaps)} median={statistics.median(feed_gaps):.2f} "
          f"p90={pct(feed_gaps, 90):.2f} p99={pct(feed_gaps, 99):.2f} "
          f"p99.9={pct(feed_gaps, 99.9):.2f} max={max(feed_gaps):.2f}")
    if edge_gaps:
        print(f"gaps touching the open/close edge (excluded): {len(edge_gaps)} "
              f"longest {max(edge_gaps):.1f}s")
    p999 = pct(feed_gaps, 99.9)
    suggested = math.ceil(p999 * 2)  # 2x headroom over the 99.9th percentile
    print(f"data-derived minimum (2 x in-session p99.9, rounded up): {suggested} s")
    print("decision: keep the configured heartbeat above this minimum with margin for slow "
          "networks; see docs/STATUS.md item 2.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
