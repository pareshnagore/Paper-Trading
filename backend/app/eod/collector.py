"""EOD daily-bar collector (Upstox historical days endpoint).

Pure parts (validation, storage decision) are separate from the HTTP fetch so
they can be tested with recorded real candle rows.

Rules:
- A candle is accepted only if its date is exactly the requested trading date.
- OHLC must be consistent: low <= open, close <= high, all > 0; volume >= 0.
- Re-running a date with the same values is UNCHANGED. A different value raises
  CONFLICT and is recorded in eod_runs; the stored bar is never overwritten.
- If no candle exists for the date, the result is MISSING. No fallback price is
  ever substituted.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import requests

SCHEMA = Path(__file__).with_name("schema.sql")
SOURCE = "upstox_historical_days"
BASE = "https://api.upstox.com/v3/historical-candle"


@dataclass(frozen=True)
class Bar:
    trade_date: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    raw: list


def connect(path: str | Path) -> sqlite3.Connection:
    c = sqlite3.connect(str(path), isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.executescript(SCHEMA.read_text(encoding="utf-8"))
    return c


def find_candle(body: dict, trade_date: str) -> list | None:
    """Return the raw candle row whose date equals trade_date, else None."""
    rows = ((body or {}).get("data") or {}).get("candles") or []
    hits = [r for r in rows if str(r[0])[:10] == trade_date]
    if len(hits) > 1:
        raise ValueError(f"duplicate candles for {trade_date}")
    return hits[0] if hits else None


def validate(row: list, trade_date: str) -> Bar:
    """Turn a raw candle row into a Bar, or raise ValueError with the reason."""
    if str(row[0])[:10] != trade_date:
        raise ValueError(f"date mismatch: {row[0]} != {trade_date}")
    o, h, l, c = (Decimal(str(x)) for x in row[1:5])
    vol = int(row[5])
    if min(o, h, l, c) <= 0:
        raise ValueError("non-positive price")
    if not (l <= o <= h and l <= c <= h):
        raise ValueError(f"inconsistent OHLC o={o} h={h} l={l} c={c}")
    if vol < 0:
        raise ValueError("negative volume")
    return Bar(trade_date, o, h, l, c, vol, row)


def fetch_days(instrument_key: str, trade_date: str, token: str, timeout: int = 30) -> dict:
    """Fetch the historical days endpoint for a window ending on trade_date."""
    enc = instrument_key.replace("|", "%7C")
    from datetime import date, timedelta
    frm = (date.fromisoformat(trade_date) - timedelta(days=10)).isoformat()
    url = f"{BASE}/{enc}/days/1/{trade_date}/{frm}"
    r = requests.get(url, headers={"Accept": "application/json",
                                   "Authorization": f"Bearer {token}"}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def store(conn: sqlite3.Connection, instrument_key: str, bar: Bar, source: str = SOURCE) -> str:
    """Store a validated bar. Returns SAVED, UNCHANGED or CONFLICT. Logs the run."""
    row = conn.execute(
        "SELECT open, high, low, close, volume FROM eod_bars WHERE instrument_key=? AND trade_date=?",
        (instrument_key, bar.trade_date),
    ).fetchone()
    new = (str(bar.open), str(bar.high), str(bar.low), str(bar.close), bar.volume)
    if row is None:
        conn.execute(
            "INSERT INTO eod_bars(instrument_key, trade_date, open, high, low, close, volume,"
            " source, fetched_at_ms, raw_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (instrument_key, bar.trade_date, *new, source, _now_ms(), json.dumps(bar.raw)),
        )
        status, detail = "SAVED", None
    elif tuple(row) == new:
        status, detail = "UNCHANGED", None
    else:
        status = "CONFLICT"
        detail = f"stored={tuple(row)} received={new}"
    conn.execute(
        "INSERT INTO eod_runs(trade_date, instrument_key, status, detail, ran_at_ms) VALUES (?,?,?,?,?)",
        (bar.trade_date, instrument_key, status, detail, _now_ms()),
    )
    return status


def record_failure(conn: sqlite3.Connection, instrument_key: str, trade_date: str,
                   status: str, detail: str) -> None:
    conn.execute(
        "INSERT INTO eod_runs(trade_date, instrument_key, status, detail, ran_at_ms) VALUES (?,?,?,?,?)",
        (trade_date, instrument_key, status, detail, _now_ms()),
    )


def collect(conn: sqlite3.Connection, instruments: list[str], trade_date: str,
            token: str, fetch=fetch_days, source: str = SOURCE) -> dict[str, str]:
    """Collect one trading date for each instrument. Never substitutes prices."""
    out: dict[str, str] = {}
    for key in instruments:
        try:
            body = fetch(key, trade_date, token)
            row = find_candle(body, trade_date)
            if row is None:
                record_failure(conn, key, trade_date, "MISSING",
                               "no candle for trade date at collection time")
                out[key] = "MISSING"
                continue
            bar = validate(row, trade_date)
            out[key] = store(conn, key, bar, source=source)
        except ValueError as exc:
            record_failure(conn, key, trade_date, "INVALID", str(exc))
            out[key] = "INVALID"
        except Exception as exc:  # network, auth, rate limit
            record_failure(conn, key, trade_date, "ERROR", repr(exc))
            out[key] = "ERROR"
    return out
