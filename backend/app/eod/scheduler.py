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
        self._push_summary(trade_date)
        return self.last_run

    def _push_summary(self, trade_date: str) -> None:
        """One notification with the day's shape per portfolio. Never blocks the EOD run."""
        try:
            from app.push import outbox as push_outbox

            conn = st.connect(self.paper_db)
            try:
                body = day_summary(conn, trade_date)
                if body:
                    push_outbox.emit(conn, "EOD", f"EOD:{trade_date}",
                                     f"Day summary {trade_date}", body, {"route": "alerts"})
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - a summary must not fail the EOD job
            log.exception("EOD summary push failed")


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


def day_summary(conn, trade_date: str) -> str:
    """Fills, charges and open positions per portfolio for one IST trade date.

    Prices are not used: after the close a mark is deliberately missing, and the summary must not
    invent one. It reports what happened and what is unprotected.
    """
    from decimal import Decimal

    from app.store import ledger, sell_legs

    y, m, d = (int(x) for x in trade_date.split("-"))
    start = int(datetime(y, m, d, tzinfo=mh.IST).timestamp() * 1000)
    end = start + 86_400_000
    lines = []
    for pid, name in conn.execute("SELECT id, name FROM portfolios ORDER BY name").fetchall():
        fills = conn.execute(
            "SELECT COUNT(*) FROM executions e JOIN trades t ON t.id = e.trade_id"
            " WHERE t.portfolio_id = ? AND e.created_at_ms >= ? AND e.created_at_ms < ?",
            (pid, start, end)).fetchone()[0]
        charged = Decimal("0")
        for (amount,) in conn.execute(
                "SELECT amount FROM charges WHERE portfolio_id = ? AND created_at_ms >= ?"
                " AND created_at_ms < ?", (pid, start, end)):
            charged += Decimal(amount)
        open_n = unprotected = 0
        for (tid,) in conn.execute("SELECT id FROM trades WHERE portfolio_id = ?", (pid,)).fetchall():
            if ledger.position(conn, tid)[0] > 0:
                open_n += 1
                if sell_legs.current_stop(conn, tid) is None:
                    unprotected += 1
        if fills or charged or open_n:
            line = f"{name}: {fills} fills, ₹{charged.quantize(Decimal('1'))} charges, {open_n} open"
            if unprotected:
                line += f", {unprotected} with no stop"
            lines.append(line)
    return "\n".join(lines)


