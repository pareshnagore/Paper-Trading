"""One-command live check for the paper-trading backend. Read-only: places no orders.

  python scripts/live_check.py [--base http://127.0.0.1:8000] [--watchlist Momentum]

Checks, in order, and prints PASS / FAIL / SKIP with the reason:
  1. backend reachable
  2. token present in backend memory (never prints it)
  3. token accepted by Upstox (profile call)
  4. feed runner running and last frame age within FEED_MAX_AGE_MS
  5. watchlist quotes: every symbol returns a price (no substitutes)
  6. alerts endpoint reachable; lists anything outstanding
  7. time context: IST clock and whether the market session is open now

Exit code 0 only if every non-skipped check passes. Output is plain text for logs.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timedelta(hours=5, minutes=30)


def get(base: str, path: str):
    req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def line(status: str, name: str, detail: str = "") -> None:
    print(f"{status:<5} {name}" + (f"  - {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--watchlist", default="Momentum")
    a = ap.parse_args()
    failed = 0

    now_ist = datetime.now(timezone.utc) + IST
    in_session = (9, 15) <= (now_ist.hour, now_ist.minute) < (15, 30) and now_ist.weekday() < 5
    line("INFO", "clock", f"IST {now_ist:%a %d %b %H:%M:%S}; continuous session "
         f"{'OPEN' if in_session else 'closed'} (holidays not checked here)")

    # 1. reachable
    try:
        st = get(a.base, "/session/status")
        line("PASS", "backend reachable", a.base)
    except Exception as e:  # noqa: BLE001
        line("FAIL", "backend reachable", f"{type(e).__name__}: {e}")
        return 1

    # 2. token in memory
    if st.get("token_set"):
        line("PASS", "token present in backend memory")
    else:
        line("FAIL", "token present in backend memory", "paste it on the Session tab")
        return 1

    # 3. token accepted by Upstox
    try:
        chk = get(a.base, "/session/check")
        if chk.get("upstox_ok"):
            line("PASS", "token accepted by Upstox", f"user_type={chk.get('user_type')}")
        else:
            failed += 1
            line("FAIL", "token accepted by Upstox", str(chk.get("reason")))
    except Exception as e:  # noqa: BLE001
        failed += 1
        line("FAIL", "token accepted by Upstox", f"{type(e).__name__}: {e}")

    # 4. feed
    try:
        fs = get(a.base, "/feed/status")
        if fs.get("runner_running") and not fs.get("feed_stale"):
            line("PASS", "feed live", f"last frame {int(fs['feed_age_ms']) // 1000}s ago")
        elif fs.get("runner_running"):
            if in_session:
                failed += 1
                line("FAIL", "feed live", "runner running but no recent frame during session")
            else:
                line("SKIP", "feed live", "runner running; no frames outside session (expected)")
        else:
            failed += 1
            line("FAIL", "feed live", "runner not running")
    except Exception as e:  # noqa: BLE001
        failed += 1
        line("FAIL", "feed live", f"{type(e).__name__}: {e}")

    # 5. quotes
    try:
        q = get(a.base, f"/watchlists/{a.watchlist}/quotes")
        rows = q.get("quotes", [])
        if not rows:
            line("SKIP", f"quotes {a.watchlist}", "watchlist empty")
        else:
            missing = [r["symbol"] for r in rows if r.get("ltp") is None]
            if missing:
                failed += 1
                line("FAIL", f"quotes {a.watchlist}", f"no price for {', '.join(missing)}")
            else:
                sample = rows[0]
                line("PASS", f"quotes {a.watchlist}", f"{len(rows)} symbols; e.g. "
                     f"{sample['symbol']} LTP {sample['ltp']} chg {sample.get('change')}")
    except urllib.error.HTTPError as e:
        failed += 1
        line("FAIL", f"quotes {a.watchlist}", f"HTTP {e.code}")
    except Exception as e:  # noqa: BLE001
        failed += 1
        line("FAIL", f"quotes {a.watchlist}", f"{type(e).__name__}: {e}")

    # 6. alerts
    try:
        al = get(a.base, "/alerts")
        n = sum(len(al[k]) for k in ("no_book_exits", "pending_eod_confirmation", "unfilled_remainders"))
        line("PASS" if n == 0 else "INFO", "alerts", "nothing outstanding" if n == 0
             else f"{n} outstanding: {json.dumps(al)[:200]}")
    except Exception as e:  # noqa: BLE001
        failed += 1
        line("FAIL", "alerts", f"{type(e).__name__}: {e}")

    print("RESULT:", "PASS" if failed == 0 else f"FAIL ({failed} check(s))")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
