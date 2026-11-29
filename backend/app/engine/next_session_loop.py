"""Runs the next-session sell executor through each session open, inside the API process.

Every trading day from the open until 09:45 IST it places the next-session limit for each
breached daily stop and converts stale limits to market. Outside that window it does nothing.
Every action is an order row or an audit row, so a restart cannot repeat a placement.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from pathlib import Path

from app.feed import market_hours as mh
from app.store import sell_legs
from app.store import store as st

log = logging.getLogger("next_session")
TICK_S = 30
WINDOW = timedelta(minutes=30)  # open .. open + 30 min: place, then convert after 15 min


def run_tick(db_path: str | Path, now: datetime) -> dict:
    """One pass. Returns what was done. Safe to call at any time."""
    if not mh.is_trading_day(now.date()):
        return {"skipped": "not a trading day"}
    open_ = datetime.combine(now.date(), mh.OPEN_T, tzinfo=mh.IST)
    if not (open_ <= now < open_ + WINDOW):
        return {"skipped": "outside open window"}
    conn = st.connect(db_path)
    try:
        res = sell_legs.run_next_session(conn, now, open_)
    finally:
        conn.close()
    if res["placed"] or res["converted"]:
        log.info("next-session placed=%d converted=%d", len(res["placed"]), len(res["converted"]))
    return res


async def run_forever(db_path: str | Path, stop: asyncio.Event, clock=None) -> None:
    clock = clock or (lambda: datetime.now(mh.IST))
    while not stop.is_set():
        try:
            run_tick(db_path, clock())
        except Exception:  # noqa: BLE001 - an executor failure must not stop the API
            log.exception("next-session tick failed; retrying next tick")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_S)
            break
        except asyncio.TimeoutError:
            pass
