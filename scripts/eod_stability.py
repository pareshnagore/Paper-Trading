"""Check whether the intraday-days candle is stable across capture times.

  python scripts/eod_stability.py 2026-11-20

Reads eod_intraday_probe rows for the date (one set per captured_ist snapshot),
compares open/high/low/close/volume of every stock across snapshots against the
latest snapshot, and prints per-snapshot counts of identical stocks.
Read-only; writes nothing.
"""
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "eod.db"


def main() -> int:
    trade_date = sys.argv[1]
    conn = sqlite3.connect(DB)
    rows = conn.execute(
        "SELECT instrument_key, symbol, captured_ist, raw_json FROM eod_intraday_probe "
        "WHERE trade_date=? AND http_status=200 ORDER BY captured_ist", (trade_date,)).fetchall()
    snaps = sorted({r[2] for r in rows})
    if len(snaps) < 2:
        print(f"only {len(snaps)} snapshot(s) for {trade_date}; need at least 2")
        return 1
    by_key = defaultdict(dict)
    sym = {}
    for key, s, cap, raw in rows:
        c = json.loads(raw)
        by_key[key][cap] = (c[1], c[2], c[3], c[4], c[5])  # open, high, low, close, volume
        sym[key] = s
    latest = snaps[-1]
    print(f"{trade_date}: snapshots {snaps}")
    for cap in snaps:
        same = sum(1 for k in by_key if cap in by_key[k] and by_key[k][cap] == by_key[k][latest])
        print(f"  {cap}: {same}/{len(by_key)} identical to latest ({latest})")
    diffs = [(sym[k], {c: by_key[k].get(c) for c in snaps})
             for k in by_key if len({v for v in by_key[k].values()}) > 1]
    print(f"stocks changing across snapshots: {len(diffs)}")
    for s, vals in diffs[:30]:
        print(f"  {s}")
        for c, v in vals.items():
            print(f"    {c}: {v}")
    return 0 if not diffs else 2


if __name__ == "__main__":
    raise SystemExit(main())
