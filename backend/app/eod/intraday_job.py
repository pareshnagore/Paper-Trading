"""EOD job at 16:30 IST: daily close from the Upstox INTRADAY days endpoint.

Runs on trading days only. For each instrument (watchlist + held):
- fetch the intraday/day endpoint and find the candle dated today (IST);
- a candle is accepted as FINAL only if the job runs at or after the 15:30 close
  AND the candle passes OHLC validation AND it is dated the trade date;
- otherwise the result is MISSING (never a substitute price).

Unverified assumption (see docs/STATUS.md): the intraday endpoint's close-of-day
candle is final by 16:30. The 20 Nov probe stored 0 of 100 rows for 15:45-16:30,
so this job records every capture (raw JSON) so the assumption can be checked.
Final values are stored via collector.store (append-only, CONFLICT on change).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from app.eod import collector as col
from app.feed import market_hours as mh

INTRADAY_BASE = "https://api.upstox.com/v3/historical-candle/intraday"
SOURCE = "upstox_intraday_days"
RUN_NOT_BEFORE = time(15, 30)   # the candle is not final before the close


def fetch_intraday_days(instrument_key: str, trade_date: str, token: str, timeout: int = 30) -> dict:
    import requests
    enc = instrument_key.replace("|", "%7C")
    r = requests.get(f"{INTRADAY_BASE}/{enc}/days/1",
                     headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
                     timeout=timeout)
    r.raise_for_status()
    return r.json()


def is_final_window(now: datetime, trade_date: str) -> bool:
    """True only if now is on trade_date (IST) at or after the 15:30 close."""
    local = now.astimezone(mh.IST)
    return local.date().isoformat() == trade_date and local.time() >= RUN_NOT_BEFORE


def collect_intraday(conn, instruments: list[str], trade_date: str, token: str,
                     now: datetime | None = None, fetch=fetch_intraday_days) -> dict[str, str]:
    """Collect the final daily close for trade_date. Never substitutes prices."""
    now = now or datetime.now(mh.IST)
    if not is_final_window(now, trade_date):
        # Refuse to store a possibly partial candle. Record the refusal per instrument.
        out = {}
        for key in instruments:
            col.record_failure(conn, key, trade_date, "MISSING",
                               f"run before close: now={now.isoformat(timespec='seconds')}")
            out[key] = "MISSING"
        return out
    return col.collect(conn, instruments, trade_date, token, fetch=fetch, source=SOURCE)


def run_eod(db_path: str | Path, instruments: list[str], trade_date: str, token: str,
            now: datetime | None = None) -> dict[str, str]:
    conn = col.connect(db_path)
    try:
        return collect_intraday(conn, instruments, trade_date, token, now=now)
    finally:
        conn.close()
