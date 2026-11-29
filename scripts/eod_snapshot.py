"""Snapshot Upstox daily candles from BOTH endpoints for a fixed ticker set.

Run ~16:30 IST on a trading day (the 'intraday' days endpoint is the candidate
EOD source; the 'historical' days endpoint is the reference).

  python scripts/eod_snapshot.py            # uses today's date (IST)
  python scripts/eod_snapshot.py 2026-11-18

Token: read from env UPSTOX_TOKEN. Never written to disk.
Output: data/eod_probe/<date>_<endpoint>.json (raw API responses + capture time).
"""
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "eod_probe"
IST = timezone(timedelta(hours=5, minutes=30))
BASE = "https://api.upstox.com/v3/historical-candle"

# 10 well-known NSE equities (instrument keys verified against NSE.json master)
TICKERS = {
    "RELIANCE": "NSE_EQ|INE002A01018",
    "TCS": "NSE_EQ|INE467B01029",
    "HDFCBANK": "NSE_EQ|INE040A01034",
    "INFY": "NSE_EQ|INE009A01021",
    "ICICIBANK": "NSE_EQ|INE090A01021",
    "SBIN": "NSE_EQ|INE062A01020",
    "ITC": "NSE_EQ|INE154A01025",
    "LT": "NSE_EQ|INE018A01030",
    "BHARTIARTL": "NSE_EQ|INE397D01024",
    "HINDUNILVR": "NSE_EQ|INE030A01027",
}


def _key_enc(key: str) -> str:
    return key.replace("|", "%7C")


def fetch(endpoint: str, key: str, trade_date: str, token: str) -> dict:
    """endpoint: 'intraday' -> /intraday/{key}/days/1
                 'historical' -> /{key}/days/1/{to}/{from}"""
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    if endpoint == "intraday":
        url = f"{BASE}/intraday/{_key_enc(key)}/days/1"
    elif endpoint == "historical":
        # look back 10 calendar days so the target date is always inside the window
        frm = (datetime.fromisoformat(trade_date) - timedelta(days=10)).date().isoformat()
        url = f"{BASE}/{_key_enc(key)}/days/1/{trade_date}/{frm}"
    else:
        raise ValueError(endpoint)
    r = requests.get(url, headers=headers, timeout=30)
    return {
        "http_status": r.status_code,
        "captured_at_ist": datetime.now(IST).isoformat(timespec="seconds"),
        "body": r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text,
    }


def main() -> int:
    token = os.environ.get("UPSTOX_TOKEN")
    if not token:
        print("UPSTOX_TOKEN not set", file=sys.stderr)
        return 2
    trade_date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(IST).date().isoformat()
    OUT.mkdir(parents=True, exist_ok=True)
    for endpoint in ("intraday", "historical"):
        payload = {"trade_date": trade_date, "endpoint": endpoint, "tickers": {}}
        for sym, key in TICKERS.items():
            payload["tickers"][sym] = fetch(endpoint, key, trade_date, token)
            time.sleep(0.3)  # stay well under rate limits
        path = OUT / f"{trade_date}_{endpoint}.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        ok = sum(1 for v in payload["tickers"].values() if v["http_status"] == 200)
        print(f"{endpoint}: {ok}/{len(TICKERS)} HTTP 200 -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
