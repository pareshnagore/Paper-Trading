"""16:30 IST scheduler: EOD collection, then daily-close stop evaluation.

Runs inside the API process (token is in memory only). Each trading day:
1. At 16:30, collect the official close for the watchlist and held instruments
   (intraday_job, which refuses to store before the 15:30 close).
2. Evaluate daily-close stops for every open trade from the stored close.
   A missing close stays PENDING_EOD_CONFIRMATION and is retried every RETRY_S
   until the next session opens. Nothing is substituted.

If no token is set when the job is due, it is skipped and reported; it does not
guess. The result of each run is kept in `last_run` for the status endpoint.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from pathlib import Path

from app.engine import stop_wiring
from app.eod import intraday_job
from app.feed import market_hours as mh
from app.store import store as st

log = logging.getLogger("scheduler")

EOD_TIME = time(16, 30)
RETRY_S = 300.0


def next_run_at(now: datetime) -> datetime:
    """Next 16:30 IST on a trading day, strictly after now."""
    local = now.astimezone(mh.IST)
    d = local.date()
    for _ in range(400):
        if mh.is_trading_day(d):
            cand = datetime.combine(d, EOD_TIME, tzinfo=mh.IST)
            if cand > local:
                return cand
        d += timedelta(days=1)
    raise RuntimeError("no trading day found; calendar missing")


class EodScheduler:
    def __init__(self, paper_db: str | Path, eod_db: str | Path, instruments: list[str],
                 token_getter) -> None:
        self.paper_db = str(paper_db)
        self.eod_db = str(eod_db)
        self.instruments = instruments
        self._token_getter = token_getter   # callable -> token or None (in-memory only)
        self.last_run: dict | None = None

    def run_once(self, trade_date: str, now: datetime) -> dict:
        """Collect the close and evaluate daily stops for one trade date."""
        token = self._token_getter()
        if not token:
            self.last_run = {"trade_date": trade_date, "skipped": "no token set"}
            log.warning("EOD skipped for %s: no token set", trade_date)
            return self.last_run
        collected = intraday_job.run_eod(self.eod_db, self.instruments, trade_date, token, now=now)
        ts_ms = int(now.timestamp() * 1000)
        stops = {}
        conn = st.connect(self.paper_db)
        try:
            # Instruments with a waiting daily-close stop-loss (not yet breached).
            open_keys = [r[0] for r in conn.execute(
                "SELECT DISTINCT t.instrument_key FROM orders o JOIN trades t ON t.id = o.trade_id "
                "WHERE o.sl_kind = 'DAILY_CLOSE' AND o.status = 'WAITING_TRIGGER' "
                "AND o.breached_on IS NULL").fetchall()]
        finally:
            conn.close()
        for key in open_keys:
            stops.update(stop_wiring.run_daily_stops(self.paper_db, self.eod_db, key, trade_date, ts_ms))
        self.last_run = {"trade_date": trade_date, "collected": collected, "stops": stops}
        log.info("EOD %s collected=%s stops=%s", trade_date, collected, stops)
        return self.last_run

    async def run_forever(self, stop: asyncio.Event, clock=None) -> None:
        clock = clock or (lambda: datetime.now(mh.IST))
        while not stop.is_set():
            now = clock()
            due = next_run_at(now)
            try:
                await asyncio.wait_for(stop.wait(), timeout=max((due - now).total_seconds(), 0.1))
                break
            except asyncio.TimeoutError:
                pass
            # Retry loop for the day: run, then keep retrying PENDING until the next session.
            day = due.date().isoformat()
            deadline = mh.next_open(due)
            while not stop.is_set():
                self.run_once(day, clock())
                pending = self.last_run and any(
                    v == "PENDING_EOD_CONFIRMATION" for v in self.last_run.get("stops", {}).values())
                if not pending or clock() >= deadline:
                    break
                try:
                    await asyncio.wait_for(stop.wait(), timeout=RETRY_S)
                    break
                except asyncio.TimeoutError:
                    pass
