"""Stop wiring: connects the live feed and the EOD store to the stop engine.

- on_quote: feeds the 15-minute candle builder and runs the intraday hard-stop check
  on each quote's LTP (with the quote's depth as the exit book).
- run_daily_stops: reads the official close from the EOD SQLite store and evaluates
  daily-close stops. A missing close is passed as None (PENDING), never substituted.

The EOD store (data/eod.db) and the trade store (data/paper.db) are separate files,
so the cross-store read is done here, in one place.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from app.engine import stop_eval
from app.engine.candles import CandleBuilder
from app.engine.matching import DepthSnapshot
from app.store import store as st


class StopWiring:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self.candles = CandleBuilder()
        self.completed: list = []        # completed 15-minute candles (kept for the 15-min stop step)

    def on_quote(self, instrument_key: str, ts_ms: int, ltp, snapshot: DepthSnapshot | None) -> list[str]:
        done = self.candles.add(instrument_key, ts_ms, ltp)
        conn = st.connect(self.db_path)
        try:
            hits = stop_eval.evaluate_intraday(conn, instrument_key, ltp, snapshot, ts_ms)
            if done is not None:
                # A completed 15-minute candle: evaluate the candle-close stop. The exit book is
                # the current snapshot, i.e. the first valid book after the candle completed.
                self.completed.append(done)
                hits += stop_eval.evaluate_candle15(conn, instrument_key, done, snapshot, ts_ms)
            return hits
        finally:
            conn.close()

    def on_feed_gap(self, instrument_key: str) -> None:
        self.candles.reset(instrument_key)


def official_close(eod_db: str | Path, instrument_key: str, trade_date: str) -> str | None:
    """Official close from the EOD store, or None if there is no stored bar for that date."""
    c = sqlite3.connect(str(eod_db))
    try:
        row = c.execute("SELECT close FROM eod_bars WHERE instrument_key = ? AND trade_date = ?",
                        (instrument_key, trade_date)).fetchone()
    except sqlite3.OperationalError:
        return None  # EOD store has no table yet: treat as not available
    finally:
        c.close()
    return None if row is None else row[0]


def run_daily_stops(paper_db: str | Path, eod_db: str | Path, instrument_key: str,
                    trade_date: str, ts_ms: int) -> dict[str, str]:
    close = official_close(eod_db, instrument_key, trade_date)
    conn = st.connect(paper_db)
    try:
        return stop_eval.evaluate_daily(conn, instrument_key, trade_date, ts_ms, close)
    finally:
        conn.close()
