"""Compare stored intraday-days candles with the historical-days endpoint, Nifty 100.

  set UPSTOX_TOKEN=...                       (never written to disk)
  python scripts/eod_compare_nifty100.py 2026-11-19

Reads eod_intraday_probe rows (HTTP 200) for the date, fetches the historical days
endpoint for the same keys, compares open/high/low/close/volume, and writes one row
per stock to eod_intraday_vs_hist. Prints a summary and the non-MATCH rows.

Statuses: MATCH, DIFF (fields listed), NO_HIST (historical has no candle for date),
NO_INTRADAY (no stored intraday row), ERROR (HTTP failure).
Exit 0 only if all 100 are MATCH.
"""
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "eod.db"
IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://api.upstox.com/v3/historical-candle"
FIELDS = ("open", "high", "low", "close", "volume")

DDL = """
CREATE TABLE IF NOT EXISTS eod_intraday_vs_hist (
    instrument_key TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    trade_date     TEXT NOT NULL,
    status         TEXT NOT NULL,
    detail         TEXT,
    checked_ist    TEXT NOT NULL,
    PRIMARY KEY (instrument_key, trade_date, checked_ist)
);
"""


def candle_for(rows, trade_date):
    for r in rows or []:
        if str(r[0]).startswith(trade_date):
            return {"open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": int(r[5])}
    return None


def fetch_hist(key, trade_date, token):
    frm = (datetime.fromisoformat(trade_date) - timedelta(days=10)).date().isoformat()
    url = f"{BASE}/{key.replace('|', '%7C')}/days/1/{trade_date}/{frm}"
    r = requests.get(url, headers={"Accept": "application/json",
                                   "Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code != 200:
        return r.status_code, None
    return 200, (r.json().get("data") or {}).get("candles") or []


def main() -> int:
    token = os.environ.get("UPSTOX_TOKEN")
    if not token:
        print("UPSTOX_TOKEN not set", file=sys.stderr)
        return 2
    trade_date = sys.argv[1]
    conn = sqlite3.connect(DB)
    conn.executescript(DDL)
    intraday = {
        k: (sym, json.loads(raw))
        for k, sym, raw in conn.execute(
            "SELECT instrument_key, symbol, raw_json FROM eod_intraday_probe "
            "WHERE trade_date=? AND http_status=200", (trade_date,))
    }
    all_keys = [r[0] for r in conn.execute(
        "SELECT DISTINCT instrument_key FROM eod_intraday_probe WHERE trade_date=?", (trade_date,))]
    checked = datetime.now(IST).isoformat(timespec="seconds")
    counts = {}
    issues = []
    for key in all_keys:
        sym = intraday.get(key, ("?", None))[0]
        if key not in intraday:
            status, detail = "NO_INTRADAY", "no stored intraday candle"
        else:
            code, rows = fetch_hist(key, trade_date, token)
            time.sleep(0.25)
            if code != 200:
                status, detail = "ERROR", f"historical HTTP {code}"
            else:
                h = candle_for(rows, trade_date)
                a = candle_for([intraday[key][1]], trade_date)
                if h is None:
                    status, detail = "NO_HIST", "historical has no candle for date"
                else:
                    diffs = []
                    for f in FIELDS:
                        same = (a[f] == h[f]) if f == "volume" else (float(a[f]) == float(h[f]))
                        if not same:
                            diffs.append(f"{f}: intraday={a[f]} hist={h[f]}")
                    status = "MATCH" if not diffs else "DIFF"
                    detail = "; ".join(diffs)
        counts[status] = counts.get(status, 0) + 1
        conn.execute("INSERT OR REPLACE INTO eod_intraday_vs_hist VALUES (?,?,?,?,?,?)",
                     (key, sym, trade_date, status, detail, checked))
        if status != "MATCH":
            issues.append(f"{sym:<12}{status:<13}{detail}")
    conn.commit()
    conn.close()
    print(f"{trade_date} comparison, {len(all_keys)} stocks: " +
          ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for line in issues[:40]:
        print("  " + line)
    if len(issues) > 40:
        print(f"  ... {len(issues) - 40} more in eod_intraday_vs_hist")
    return 0 if counts.get("MATCH") == len(all_keys) else 1


if __name__ == "__main__":
    raise SystemExit(main())
