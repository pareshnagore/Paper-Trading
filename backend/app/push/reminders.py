"""15:20 IST reminder: check the volume scan in Chartink.

Runs inside the API process on every trading day. The push is keyed SCAN:<date>, so a restart
after 15:20 cannot send it twice. A year with no holiday calendar loaded skips the day and logs
it instead of raising out of the task, so one missing calendar never kills the reminder.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time

from app.feed import market_hours as mh
from app.push import outbox
from app.store import store as st

log = logging.getLogger("reminder")

REMINDER_TIME = time(15, 20)
RETRY_S = 3600.0

# The owner's wording: a nudge to look at his Chartink scan before the 15:30 close.
TITLE = "Volume scan"
BODY = "Check Volume Scan in Chartink"
KIND = "REMIND"


def next_run_at(now: datetime) -> datetime:
    """Next 15:20 IST on a trading day, strictly after now."""
    return mh.walk_to(now.astimezone(mh.IST), REMINDER_TIME, strict=True, days=400)


class ReminderScheduler:
    def __init__(self, paper_db) -> None:
        self.paper_db = str(paper_db)
        self.last_run: dict | None = None

    def run_once(self, now: datetime) -> dict:
        """Send today's reminder once. Never raises for a calendar or push problem."""
        local = now.astimezone(mh.IST)
        day = local.date().isoformat()
        try:
            trading = mh.is_trading_day(local.date())
        except ValueError as e:
            log.warning("reminder skipped for %s: %s", day, e)
            self.last_run = {"trade_date": day, "skipped": str(e)}
            return self.last_run
        if not trading:
            self.last_run = {"trade_date": day, "skipped": "not a trading day"}
            return self.last_run
        conn = st.connect(self.paper_db)
        try:
            new = outbox.emit(conn, KIND, f"SCAN:{day}", TITLE, BODY, {"route": "alerts"})
        finally:
            conn.close()
        self.last_run = {"trade_date": day, "sent": new}
        log.info("reminder %s for %s", "queued" if new else "already queued", day)
        return self.last_run

    async def run_forever(self, stop: asyncio.Event, clock=None) -> None:
        clock = clock or (lambda: datetime.now(mh.IST))
        while not stop.is_set():
            now = clock()
            try:
                due = next_run_at(now)
            except (ValueError, RuntimeError) as e:
                log.warning("reminder cannot be scheduled (%s); retrying in an hour", e)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=RETRY_S)
                    break
                except asyncio.TimeoutError:
                    continue
            log.info("reminder: next at %s", due.isoformat())
            try:
                await asyncio.wait_for(stop.wait(), timeout=max((due - now).total_seconds(), 0.1))
                break
            except asyncio.TimeoutError:
                pass
            self.run_once(clock())
