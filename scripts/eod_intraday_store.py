"""Store today's daily candle from the Upstox INTRADAY days endpoint for Nifty 100.

  set UPSTOX_TOKEN=...
  python scripts/eod_intraday_store.py 2026-11-19

Source: NSE Nifty 100 constituent list (data/eod_probe/ind_nifty100list.csv),
mapped to NSE_EQ instrument keys via archive/NSE.json.gz (ISIN match).
Writes to eod_intraday_probe (separate from eod_bars, which holds only confirmed
historical candles). Read-only against the API; token is never written to disk.
"""
import csv
import gzip
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "data" / "eod_probe" / "ind_nifty100list.csv"
MASTER = ROOT / "archive" / "NSE.json.gz"
DB = ROOT / "data" / "eod.db"
IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://api.upstox.com/v3/historical-candle/intraday"

DDL = """
CREATE TABLE IF NOT EXISTS eod_intraday_probe (
    instrument_key TEXT NOT NULL,
    symbol         TEXT NOT NULL,
    trade_date     TEXT NOT NULL,
    open           TEXT, high TEXT, low TEXT, close TEXT,
    volume         INTEGER,
    http_status    INTEGER NOT NULL,
    raw_json       TEXT NOT NULL,
    captured_ist   TEXT NOT NULL,
    PRIMARY KEY (instrument_key, trade_date, captured_ist)
);
"""


def nifty100_keys():
    isin_to_sym = {}
    with CSV.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            isin_to_sym[row["ISIN Code"].strip()] = row["Symbol"].strip()
    master = json.load(gzip.open(MASTER, "rt", encoding="utf-8"))
    key_for = {}
    for item in master:
        if item.get("segment") == "NSE_EQ" and item.get("isin") in isin_to_sym:
            key_for[item["isin"]] = (item["instrument_key"], isin_to_sym[item["isin"]])
    missing = [s for i, s in isin_to_sym.items() if i not in key_for]
    return [key_for[i] for i in isin_to_sym if i in key_for], missing


def main() -> int:
    token = os.environ.get("UPSTOX_TOKEN")
    if not token:
        print("UPSTOX_TOKEN not set", file=sys.stderr)
        return 2
    trade_date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(IST).date().isoformat()
    pairs, missing = nifty100_keys()
    print(f"constituents: {len(pairs)} mapped, {len(missing)} unmapped {missing}")
    conn = sqlite3.connect(DB)
    conn.executescript(DDL)
    captured = datetime.now(IST).isoformat(timespec="seconds")
    ok = 0
    for key, sym in pairs:
        url = f"{BASE}/{key.replace('|', '%7C')}/days/1"
        r = requests.get(url, headers={"Accept": "application/json",
                                       "Authorization": f"Bearer {token}"}, timeout=30)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        rows = (body.get("data") or {}).get("candles") or []
        row = next((c for c in rows if str(c[0]).startswith(trade_date)), None)
        if r.status_code == 200 and row:
            ok += 1
            conn.execute(
                "INSERT OR REPLACE INTO eod_intraday_probe (instrument_key, symbol, trade_date, open, high, low, close, volume, http_status, raw_json, captured_ist) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, sym, trade_date, str(row[1]), str(row[2]), str(row[3]), str(row[4]),
                 int(row[5]), r.status_code, json.dumps(row), captured))
        else:
            conn.execute(
                "INSERT OR REPLACE INTO eod_intraday_probe (instrument_key, symbol, trade_date, open, high, low, close, volume, http_status, raw_json, captured_ist) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, sym, trade_date, None, None, None, None, None, r.status_code,
                 json.dumps({"no_candle_for_date": trade_date}), captured))
        time.sleep(0.25)
    conn.commit()
    conn.close()
    print(f"{ok}/{len(pairs)} stored for {trade_date} in eod_intraday_probe")
    return 0 if ok == len(pairs) and not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
