"""Refresh archive/NSE.json.gz from Upstox. Monthly chore: the 10th, 08:00 IST (crontab).

Why it matters: this file decides what the add box can find and which series a stock sits in (EQ, or
BE = trade-for-trade). A stale dump does not error - it silently hides a symbol you want, or labels a
stock with the wrong series. HFCL sitting in BE is exactly the kind of move a refresh picks up.

Two rules, both about failing safely:

1. Verify before replacing. The download must gunzip into a JSON list, hold thousands of NSE_EQ rows,
   and keep a sane share of the previous EQ+BE count. A truncated or wrong-segment download must never
   become the master.
2. Replace atomically. Write a temp file, keep the old one as NSE.json.gz.prev, then os.replace. A
   reader either sees the whole old file or the whole new one, never a half-written master.

The backend reloads the master when the file's mtime or size changes, so no restart is needed.

Exit code is 0 only when the file was replaced (or nothing changed); any failure leaves the live file
exactly as it was and exits 1, which shows up in the cron log.
"""
from __future__ import annotations

import gzip
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path

URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "archive" / "NSE.json.gz"

MIN_ROWS = 50_000        # a full NSE dump is ~89k rows across all segments
MIN_EQUITY = 2_000       # EQ + BE together are ~3k; below this the segment filter found nothing
MIN_SHARE = 0.80         # and they must not shrink by more than a fifth overnight
TIMEOUT = 120


def equity(rows: list[dict]) -> dict[str, str]:
    """trading symbol -> series, for the two series the app treats as equity."""
    out = {}
    for r in rows:
        if r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", "BE"):
            out.setdefault(r["trading_symbol"].upper(), r["instrument_type"])
    return out


def series_moves(before: dict[str, str], after: dict[str, str]) -> list[str]:
    moves = []
    for sym in sorted(set(before) & set(after)):
        if before[sym] != after[sym]:
            moves.append(f"{sym} {before[sym]}->{after[sym]}")
    added = sorted(set(after) - set(before))
    dropped = sorted(set(before) - set(after))
    if added:
        moves.append(f"+{len(added)} new ({', '.join(added[:6])}{' ...' if len(added) > 6 else ''})")
    if dropped:
        moves.append(f"-{len(dropped)} gone ({', '.join(dropped[:6])}{' ...' if len(dropped) > 6 else ''})")
    return moves


def main() -> int:
    before_rows: list[dict] = []
    if MASTER.exists():
        with gzip.open(MASTER, "rt", encoding="utf-8") as f:
            before_rows = json.load(f)
    before = equity(before_rows)
    print(f"current master: {len(before_rows)} rows, {len(before)} equity symbols")

    try:
        with urllib.request.urlopen(URL, timeout=TIMEOUT) as res:
            raw = res.read()
    except Exception as e:                                   # noqa: BLE001 - any failure is a no-op
        print(f"FAILED to download: {e}", file=sys.stderr)
        return 1

    try:
        rows = json.loads(gzip.decompress(raw))
    except Exception as e:                                   # noqa: BLE001
        print(f"FAILED: payload is not a gzip JSON file ({e})", file=sys.stderr)
        return 1

    if not isinstance(rows, list) or len(rows) < MIN_ROWS:
        print(f"FAILED: {len(rows) if isinstance(rows, list) else 'not a list'} rows, "
              f"expected at least {MIN_ROWS}", file=sys.stderr)
        return 1

    after = equity(rows)
    if len(after) < MIN_EQUITY:
        print(f"FAILED: only {len(after)} equity symbols, expected at least {MIN_EQUITY}",
              file=sys.stderr)
        return 1
    if before and len(after) < len(before) * MIN_SHARE:
        print(f"FAILED: {len(after)} equity symbols is under {MIN_SHARE:.0%} of the current "
              f"{len(before)} - treating it as truncated", file=sys.stderr)
        return 1

    tmp = MASTER.with_name(MASTER.name + ".tmp")
    tmp.write_bytes(raw)
    if MASTER.exists():
        shutil.copy2(MASTER, MASTER.with_name(MASTER.name + ".prev"))
    os.replace(tmp, MASTER)                                  # atomic: no reader sees a partial file

    t2t = sum(1 for v in after.values() if v == "BE")
    print(f"new master: {len(rows)} rows, {len(after)} equity symbols ({t2t} trade-for-trade)")
    moves = series_moves(before, after)
    print("changes: " + ("; ".join(moves) if moves else "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
