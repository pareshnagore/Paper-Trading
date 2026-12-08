"""15:20 reminder: one push per trading day, silent on weekends, holidays and unknown years."""

import asyncio
import datetime as dt

import pytest

from app.feed import market_hours as mh
from app.push.reminders import BODY, ReminderScheduler, TITLE, next_run_at
from app.store import store as st


def ist(day: str, hour: int, minute: int = 0):
    y, m, d = (int(x) for x in day.split("-"))
    return dt.datetime(y, m, d, hour, minute, tzinfo=mh.IST)


@pytest.fixture()
def scheduler(tmp_path):
    return ReminderScheduler(tmp_path / "paper.db")


def _events(db_path):
    conn = st.connect(db_path)
    try:
        return [dict(r) for r in conn.execute(
            "SELECT kind, dedupe_key, title, body FROM push_events ORDER BY id")]
    finally:
        conn.close()


def test_the_reminder_fires_once_on_a_trading_day(scheduler, tmp_path):
    res = scheduler.run_once(ist("2026-12-09", 15, 20))
    assert res == {"trade_date": "2026-12-09", "sent": True}
    rows = _events(tmp_path / "paper.db")
    assert [(r["kind"], r["title"], r["body"]) for r in rows] == [("REMIND", TITLE, BODY)]
    assert rows[0]["dedupe_key"] == "SCAN:2026-12-09"


def test_a_restart_after_1520_does_not_send_it_twice(scheduler, tmp_path):
    assert scheduler.run_once(ist("2026-12-09", 15, 20))["sent"] is True
    assert scheduler.run_once(ist("2026-12-09", 15, 21))["sent"] is False
    assert len(_events(tmp_path / "paper.db")) == 1


def test_the_next_day_gets_its_own_reminder(scheduler, tmp_path):
    scheduler.run_once(ist("2026-12-09", 15, 20))
    scheduler.run_once(ist("2026-12-10", 15, 20))
    assert sorted(r["dedupe_key"] for r in _events(tmp_path / "paper.db")) == [
        "SCAN:2026-12-09", "SCAN:2026-12-10"]


def test_saturday_and_a_holiday_are_silent(scheduler, tmp_path):
    assert scheduler.run_once(ist("2026-12-12", 15, 20))["skipped"] == "not a trading day"
    # 26 Jan 2026 is in the loaded holiday calendar.
    assert scheduler.run_once(ist("2026-01-26", 15, 20))["skipped"] == "not a trading day"
    assert _events(tmp_path / "paper.db") == []


def test_a_year_without_a_calendar_skips_instead_of_raising(scheduler, tmp_path):
    res = scheduler.run_once(ist("2027-01-04", 15, 20))
    assert "no holiday calendar" in res["skipped"]
    assert _events(tmp_path / "paper.db") == []


def test_next_run_is_1520_on_the_next_trading_day():
    # Friday after the close -> Monday 15:20.
    assert next_run_at(ist("2026-12-11", 15, 45)) == ist("2026-12-14", 15, 20)
    # Before the reminder -> the same day.
    assert next_run_at(ist("2026-12-09", 9, 15)) == ist("2026-12-09", 15, 20)


def test_the_loop_sends_at_the_due_time_and_stops(scheduler, tmp_path):
    base = ist("2026-12-09", 15, 20)
    # Just under a second before the due time: the loop's real wait is floored at 0.1 s, so the
    # test only waits that long before the fake clock passes 15:20.
    state = {"now": base - dt.timedelta(milliseconds=50)}
    stop = asyncio.Event()

    async def run():
        task = asyncio.create_task(scheduler.run_forever(stop, clock=lambda: state["now"]))
        await asyncio.sleep(0.02)
        state["now"] = base + dt.timedelta(milliseconds=10)
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(run())
    assert [r["dedupe_key"] for r in _events(tmp_path / "paper.db")] == ["SCAN:2026-12-09"]
