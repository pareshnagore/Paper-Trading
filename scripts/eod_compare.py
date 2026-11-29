"""Compare intraday-days vs historical-days candles from eod_snapshot.py output.

  python scripts/eod_compare.py 2026-11-18

Reads data/eod_probe/<date>_intraday.json and <date>_historical.json and reports,
per ticker, whether the candle for <date> matches on O/H/L/C and volume.
Prints a table; exits 1 if any ticker is missing or mismatched.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "eod_probe"
FIELDS = ("open", "high", "low", "close", "volume")


def candle_for(body: dict, trade_date: str):
    """Return the candle dict for trade_date from an Upstox candles response, or None."""
    if not isinstance(body, dict):
        return None
    rows = (body.get("data") or {}).get("candles") or []
    for row in rows:
        # row: [ts, open, high, low, close, volume, oi]
        if str(row[0]).startswith(trade_date):
            return {"open": row[1], "high": row[2], "low": row[3],
                    "close": row[4], "volume": row[5]}
    return None


def load(endpoint: str, trade_date: str) -> dict:
    path = OUT / f"{trade_date}_{endpoint}.json"
    if not path.exists():
        raise SystemExit(f"missing {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: eod_compare.py YYYY-MM-DD", file=sys.stderr)
        return 2
    trade_date = sys.argv[1]
    intraday = load("intraday", trade_date)
    historical = load("historical", trade_date)

    bad = 0
    print(f"{'TICKER':<12}{'INTRADAY C':>12}{'HIST C':>12}  {'RESULT':<10} DIFFS")
    for sym in intraday["tickers"]:
        a = candle_for(intraday["tickers"][sym]["body"], trade_date)
        h = candle_for(historical["tickers"].get(sym, {}).get("body"), trade_date)
        if a is None or h is None:
            bad += 1
            ca = a["close"] if a else "-"
            ch = h["close"] if h else "-"
            print(f"{sym:<12}{str(ca):>12}{str(ch):>12}  {'MISSING':<10} "
                  f"intraday={'yes' if a else 'no'} historical={'yes' if h else 'no'}")
            continue
        diffs = [f"{f}:{a[f]}!={h[f]}" for f in FIELDS if a[f] != h[f]]
        if diffs:
            bad += 1
        print(f"{sym:<12}{a['close']:>12}{h['close']:>12}  "
              f"{'MATCH' if not diffs else 'DIFF':<10} {' '.join(diffs)}")

    print(f"\n{len(intraday['tickers']) - bad}/{len(intraday['tickers'])} tickers match on all fields")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
