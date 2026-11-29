"""Recorder health check: is the day's recording complete, parseable, and measurable?

  python scripts/recorder_check.py data/recordings/<file>.jsonl

Read-only. Checks, and prints PASS / WARN / FAIL for each:
  1. file is readable and every line is valid JSON with recv_ms and raw_b64
  2. frames are in receive-time order (no backwards steps)
  3. every frame parses through the feed adapter (parse errors counted)
  4. in-session coverage: frames inside 09:15-15:30 IST and the longest in-session silence
  5. crossed and one-sided books in the session window (known open item; reported, not failed)
  6. the in-session gap distribution, for the heartbeat decision

WARN means the data needs a human look; FAIL means the recording cannot be trusted for replay.
"""
import base64
import json
import math
import statistics
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.feed.adapter import QuoteEvent, parse_frame  # noqa: E402

IST = timedelta(hours=5, minutes=30)
OPEN, CLOSE = (9, 15), (15, 30)


def in_session(ms: int) -> bool:
    t = datetime.fromtimestamp(ms / 1000, timezone.utc) + IST
    return OPEN <= (t.hour, t.minute) < CLOSE


def fmt_ist(ms: int) -> str:
    return f"{datetime.fromtimestamp(ms / 1000, timezone.utc) + IST:%H:%M:%S}"


def pct(xs, p):
    xs = sorted(xs)
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


def main(path: str) -> int:
    p = Path(path)
    verdicts = []

    def v(level, name, detail=""):
        verdicts.append(level)
        print(f"{level:<5} {name}" + (f"  - {detail}" if detail else ""))

    frames = bad_json = 0
    backwards = parse_errors = quotes = 0
    last_recv = None
    in_sess_frames = 0
    gaps = []
    gap_events = []
    edge_gaps = []
    last_in = None
    crossed = one_sided = 0
    crossed_first = crossed_last = None
    try:
        fh = p.open(encoding="utf-8")
    except OSError as e:
        v("FAIL", "file readable", str(e))
        return 1
    with fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                r = json.loads(line)
                recv = int(r["recv_ms"])
                raw = base64.b64decode(r["raw_b64"])
            except (ValueError, KeyError, TypeError):
                bad_json += 1
                continue
            frames += 1
            if last_recv is not None and recv < last_recv:
                backwards += 1
            else:
                if last_recv is not None:
                    gap_s = (recv - last_recv) / 1000
                    # Only gaps wholly inside the session count; edge gaps are reported apart.
                    if in_session(recv) and in_session(last_recv):
                        gaps.append(gap_s)
                        gap_events.append((gap_s, last_recv, recv))
                    else:
                        edge_gaps.append(gap_s)
                last_recv = recv
            if in_session(recv):
                in_sess_frames += 1
            try:
                evs = parse_frame(raw, recv) or []
            except Exception:  # noqa: BLE001 - count every adapter failure
                parse_errors += 1
                continue
            for ev in evs:
                if isinstance(ev, QuoteEvent) and ev.snapshot is not None:
                    quotes += 1
                    b, a = ev.snapshot.bids, ev.snapshot.asks
                    if in_session(recv):
                        if b and a and b[0].price >= a[0].price:
                            crossed += 1
                            crossed_first = crossed_first or recv
                            crossed_last = recv
                        elif not (b and a):
                            one_sided += 1

    v("PASS" if bad_json == 0 else "FAIL", "file readable, valid JSON lines",
      f"frames={frames} bad_lines={bad_json}")
    v("PASS" if backwards == 0 else "WARN", "receive time order",
      f"backwards steps={backwards}")
    v("PASS" if parse_errors == 0 else "FAIL", "frames parse through adapter",
      f"parse errors={parse_errors} quotes={quotes}")
    if not gaps:
        v("WARN", "in-session coverage", f"in-session frames={in_sess_frames}; no gaps measured")
    else:
        v("PASS" if in_sess_frames > 0 else "WARN", "in-session coverage",
          f"in-session frames={in_sess_frames}")
        # Gaps longer than 60 s inside a session day are reported with their start and end
        # IST time: a multi-minute silence during trading is a real outage, not an edge.
        long_gaps = [g for g in gap_events if g[0] > 60]
        for g, t0, t1 in long_gaps[:5]:
            v("WARN", "long in-session silence", f"{g:.0f}s from {fmt_ist(t0)} to {fmt_ist(t1)} IST")
        if edge_gaps:
            v("INFO", "gaps at session edges (excluded)", f"n={len(edge_gaps)} "
              f"longest={max(edge_gaps):.0f}s (pre-open / post-close silence is expected)")
        p999 = pct(gaps, 99.9)
        v("PASS" if max(gaps) < 10 else "WARN", "in-session silence",
          f"median={statistics.median(gaps):.2f}s p99.9={p999:.2f}s max={max(gaps):.2f}s "
          f"(heartbeat in code = 10s)")
    if crossed or one_sided:
        v("INFO", "session-window book quality",
          f"crossed={crossed} one_sided={one_sided} "
          f"(first {fmt_ist(crossed_first) if crossed_first else '-'}, "
          f"last {fmt_ist(crossed_last) if crossed_last else '-'}); guard refuses these")
    else:
        v("PASS", "session-window book quality", "no crossed or one-sided books in session")

    failed = verdicts.count("FAIL")
    print(f"RESULT: {'FAIL' if failed else ('WARN' if 'WARN' in verdicts else 'PASS')}")
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
