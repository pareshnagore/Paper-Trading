"""15:30 IST cutoff: expire DAY orders, keep GTC orders.

Runs at each trading-day close and once at startup for the most recent cutoff,
so a process that was down at 15:30 still expires its DAY orders on restart.
The sweep is idempotent (see store.expire_day_orders).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path

from app.feed import market_hours as mh
from app.store import store as st

log = logging.getLogger("cutoff")


def sweep(db_path: str | Path, cutoff: datetime) -> list[str]:
    """Expire DAY orders created before `cutoff`. Returns expired order ids."""
    conn = st.connect(db_path)
    try:
        ids = st.expire_day_orders(conn, int(cutoff.timestamp() * 1000))
    finally:
        conn.close()
    log.info("cutoff %s expired=%d", cutoff.isoformat(), len(ids))
    return ids


def startup_sweep(db_path: str | Path, now: datetime | None = None) -> list[str]:
    now = now or datetime.now(mh.IST)
    return sweep(db_path, mh.last_cutoff_before(now))


async def run_forever(db_path: str | Path, stop: asyncio.Event) -> None:
    """Sleep to each next 15:30 close and sweep. Exits when `stop` is set."""
    startup_sweep(db_path)
    while not stop.is_set():
        now = datetime.now(mh.IST)
        cut = mh.next_cutoff_after(now)
        wait_s = (cut - now).total_seconds()
        try:
            await asyncio.wait_for(stop.wait(), timeout=max(wait_s, 0.1))
            break  # stop was set
        except asyncio.TimeoutError:
            sweep(db_path, cut)
