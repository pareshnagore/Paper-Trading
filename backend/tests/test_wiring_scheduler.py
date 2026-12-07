"""Stop wiring into the runner, gap reset on reconnect, and the 16:30 EOD scheduler."""

import asyncio
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app.engine import stop_wiring
from app.engine.matching import DepthSnapshot, Level
from app.feed import market_hours as mh
from app.feed.adapter import QuoteEvent, StatusEvent
from app.feed.runner import FeedRunner
from app.feed.freshness import IST_OFFSET_MS
from app.eod import scheduler as sch
from tests.conftest import KEY

DAY = 86_400_000
TODAY_0930 = 20_000 * DAY - IST_OFFSET_MS + 9 * 3600_000 + 30 * 60_000


def _quote(ex, rx=None, ltp=D("1385")):
    rx = rx or ex
    snap = DepthSnapshot(f"{KEY}@{ex}", KEY, ex, rx, (Level(D("1385"), 10),), (Level(D("1385.05"), 10),))
    return QuoteEvent(KEY, ex, rx, ltp, snap)


def _open(r):
    r.handle_event(StatusEvent({"NSE_EQ": "NORMAL_OPEN"}, TODAY_0930))


# ---- runner hooks ----

def test_quote_hook_runs_only_for_matchable_current_quotes():
    seen, matched = [], []
    r = FeedRunner("t" * 40, [KEY], lambda k, s: matched.append(k) or {}, health=None,
                   on_quote_hook=lambda k, ts, ltp, s: seen.append((k, ts)))
    r.handle_event(_quote(TODAY_0930))         # not open yet: no hook, no match
    assert seen == [] and matched == []
    _open(r)
    r.handle_event(_quote(TODAY_0930 - DAY, rx=TODAY_0930))   # prior-day exchange stamp: no hook
    assert seen == []
    r.handle_event(_quote(TODAY_0930))
    assert len(seen) == 1 and len(matched) == 1


def test_failing_stop_hook_does_not_block_matching():
    matched = []
    def bad(*a):
        raise RuntimeError("stop db locked")
    r = FeedRunner("t" * 40, [KEY], lambda k, s: matched.append(k) or {}, health=None,
                   on_quote_hook=bad)
    _open(r)
    r.handle_event(_quote(TODAY_0930))
    assert matched == [KEY]


def test_gap_hook_called_for_every_subscribed_key():
    gaps = []
    r = FeedRunner("t" * 40, [KEY, "NSE_EQ|X"], lambda k, s: {}, health=None,
                   on_gap_hook=gaps.append)
    r.handle_gap()
    assert sorted(gaps) == sorted([KEY, "NSE_EQ|X"])


def test_gap_hook_absent_is_harmless():
    r = FeedRunner("t" * 40, [KEY], lambda k, s: {}, health=None)
    r.handle_gap()  # no error


# ---- stop wiring: quote path resets candles on gap ----

def test_wiring_gap_breaks_candle(tmp_path):
    from app.store import store as st
    p = tmp_path / "paper.db"
    st.connect(p).close()
    w = stop_wiring.StopWiring(p)
    t = TODAY_0930
    w.on_quote(KEY, t, D("100"), None)
    w.on_feed_gap(KEY)
    w.on_quote(KEY, t + 16 * 60_000, D("101"), None)   # next bucket: old one is broken
    assert w.completed == []


# ---- scheduler ----

def test_next_run_is_1630_on_next_trading_day():
    now = datetime(2026, 11, 23, 17, 0, tzinfo=mh.IST)   # after 16:30 Monday
    assert sch.next_run_at(now) == datetime(2026, 11, 25, 16, 30, tzinfo=mh.IST)  # Tue 24 is a holiday


def test_next_run_before_1630_same_day():
    now = datetime(2026, 11, 23, 10, 0, tzinfo=mh.IST)
    assert sch.next_run_at(now) == datetime(2026, 11, 23, 16, 30, tzinfo=mh.IST)


def test_run_once_skips_without_token(tmp_path):
    s = sch.EodScheduler(tmp_path / "p.db", tmp_path / "e.db", [KEY], lambda: None)
    res = s.run_once("2026-11-23", datetime(2026, 11, 23, 16, 30, tzinfo=mh.IST))
    assert res["skipped"] == "no token set"


def test_run_once_collects_then_evaluates_open_daily_stops(tmp_path, monkeypatch):
    from app.store import store as st
    from app.engine import stops as sp
    from app.store import sell_legs as ss
    from app.engine.matching import OrderType, Side
    paper = tmp_path / "p.db"
    c = st.connect(paper)
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    pid = st.create_portfolio(c, "Momentum", D("500000"))
    tid = st.create_trade(c, pid, KEY)
    oid = st.place_order(c, tid, Side.BUY, OrderType.LIMIT, 10, D("1400"))
    with st._tx(c):
        c.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
                  " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (oid, tid, "BUY", "1400", 10, "s", 0, 1, 1, 1))
    c.execute("UPDATE trades SET status='OPEN' WHERE id=?", (tid,))
    ss.set_stop(c, tid, sp.DAILY, D("1380"))
    c.close()

    # stub the EOD collection: no network, and it writes a close of 1379 (a breach)
    def fake_run_eod(eod_db, instruments, trade_date, token, now=None):
        conn = sqlite3_conn(eod_db)
        conn.execute("INSERT OR REPLACE INTO eod_bars VALUES (?,?,?)", (KEY, trade_date, "1379.00"))
        conn.commit(); conn.close()
        return {KEY: "SAVED"}
    monkeypatch.setattr(sch.intraday_job, "run_eod", fake_run_eod)

    s = sch.EodScheduler(paper, tmp_path / "eod.db", [KEY], lambda: "t" * 40)
    res = s.run_once("2026-11-23", datetime(2026, 11, 23, 16, 30, tzinfo=mh.IST))
    assert res["collected"] == {KEY: "SAVED"}
    assert list(res["stops"].values()) == ["BREACHED"]


def test_instruments_are_resolved_on_every_run(tmp_path, monkeypatch):
    """A symbol added during the session must be collected tonight, not after a restart."""
    seen = []

    def fake_run_eod(eod_db, instruments, trade_date, token, now=None):
        seen.append(list(instruments))
        return {}

    monkeypatch.setattr(sch.intraday_job, "run_eod", fake_run_eod)
    keys = [KEY]
    s = sch.EodScheduler(tmp_path / "p.db", tmp_path / "e.db", lambda: list(keys),
                         lambda: "t" * 40)
    when = datetime(2026, 11, 23, 16, 30, tzinfo=mh.IST)
    s.run_once("2026-11-23", when)
    keys.append("NSE_EQ|INE009A01021")  # added to a watchlist during the day
    s.run_once("2026-11-23", when)
    assert seen == [[KEY], [KEY, "NSE_EQ|INE009A01021"]]


def sqlite3_conn(path):
    import sqlite3
    c = sqlite3.connect(str(path))
    c.execute("CREATE TABLE IF NOT EXISTS eod_bars (instrument_key TEXT, trade_date TEXT, close TEXT,"
              " PRIMARY KEY (instrument_key, trade_date))")
    return c
