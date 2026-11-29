"""Daily EOD collection run. Run ~16:30 IST on trading days (schedule added later).

  set UPSTOX_TOKEN=...          (never written to disk)
  python scripts/eod_run.py                  # today (IST)
  python scripts/eod_run.py 2026-11-17       # a specific date

Instruments come from config/watchlist.txt (one instrument_key per line,
# comments allowed). Output: rows in data/eod.db, results printed.
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.eod import collector  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
WATCHLIST = ROOT / "config" / "watchlist.txt"
DB = ROOT / "data" / "eod.db"


def load_watchlist(path: Path) -> list[str]:
    keys = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.split("#", 1)[0].strip()   # drop full-line and inline comments
        if s:
            keys.append(s)
    return keys


def main() -> int:
    token = os.environ.get("UPSTOX_TOKEN")
    if not token:
        print("UPSTOX_TOKEN not set", file=sys.stderr)
        return 2
    trade_date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(IST).date().isoformat()
    keys = load_watchlist(WATCHLIST)
    DB.parent.mkdir(parents=True, exist_ok=True)
    conn = collector.connect(DB)
    try:
        res = collector.collect(conn, keys, trade_date, token)
    finally:
        conn.close()
    bad = {k: v for k, v in res.items() if v not in ("SAVED", "UNCHANGED")}
    for k, v in res.items():
        print(f"{trade_date} {v:<10} {k}")
    print(f"{len(res) - len(bad)}/{len(res)} ok")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
