"""15-minute candles, daily-stop cross-store read, and quote-to-stop wiring."""

import sqlite3
from datetime import datetime
from decimal import Decimal as D

import pytest

from app.engine.candles import BUCKET_MS, CandleBuilder, bucket_start
from app.engine.matching import DepthSnapshot, Level, OrderType, Side
from app.engine import stops as sp
from app.engine.stop_wiring import StopWiring, official_close, run_daily_stops
from app.feed import market_hours as mh
from app.store import sell_legs as ss
from app.store import store as st
from tests.conftest import KEY

T0 = int(datetime(2026, 11, 23, 10, 0, tzinfo=mh.IST).timestamp() * 1000)  # 10:00 is a bucket start


def ms(hh, mm, ss_=0):
    return int(datetime(2026, 11, 23, hh, mm, ss_, tzinfo=mh.IST).timestamp() * 1000)


# ---- candle builder ----

def test_bucket_aligns_to_ist_quarter_hours():
    assert bucket_start(ms(10, 7)) == ms(10, 0)
    assert bucket_start(ms(10, 15)) == ms(10, 15)
    assert bucket_start(ms(10, 29, 59)) == ms(10, 15)


def test_ohlc_within_bucket_and_emit_on_next_bucket():
    b = CandleBuilder()
    assert b.add(KEY, ms(10, 0, 1), D("100")) is None
    assert b.add(KEY, ms(10, 5), D("103")) is None
    assert b.add(KEY, ms(10, 9), D("98")) is None
    assert b.add(KEY, ms(10, 14), D("101")) is None
    done = b.add(KEY, ms(10, 15, 1), D("102"))
    assert (done.open, done.high, done.low, done.close, done.ticks) == (D("100"), D("103"), D("98"), D("101"), 4)
    assert done.bucket_start_ms == ms(10, 0)


def test_in_progress_bucket_is_never_returned_as_completed():
    b = CandleBuilder()
    b.add(KEY, ms(10, 0), D("100"))
    assert b.add(KEY, ms(10, 3), D("101")) is None
    assert b.open_candle(KEY).close == D("101")


def test_gap_breaks_the_bucket_that_spans_it():
    b = CandleBuilder()
    b.add(KEY, ms(10, 0), D("100"))
    b.reset(KEY)                                  # feed gap inside 10:00 bucket
    assert b.add(KEY, ms(10, 9), D("101")) is None
    # the 10:00 bucket (now with a gap) is not emitted as complete
    assert b.add(KEY, ms(10, 15), D("102")) is None
    # the next bucket after that is clean and emits
    done = b.add(KEY, ms(10, 30), D("103"))
    assert done.bucket_start_ms == ms(10, 15)


def test_late_tick_does_not_rewrite_history():
    b = CandleBuilder()
    b.add(KEY, ms(10, 15), D("100"))
    assert b.add(KEY, ms(10, 2), D("50")) is None
    assert b.open_candle(KEY).low == D("100")


# ---- daily close: cross-store read ----

def test_official_close_none_when_eod_table_absent(tmp_path):
    eod = tmp_path / "eod.db"
    sqlite3.connect(eod).close()
    assert official_close(eod, KEY, "2026-11-23") is None


def test_official_close_reads_stored_bar(tmp_path):
    eod = tmp_path / "eod.db"
    c = sqlite3.connect(eod)
    c.execute("CREATE TABLE eod_bars (instrument_key TEXT, trade_date TEXT, close TEXT)")
    c.execute("INSERT INTO eod_bars VALUES (?,?,?)", (KEY, "2026-11-23", "1356.6"))
    c.commit(); c.close()
    assert official_close(eod, KEY, "2026-11-23") == "1356.6"
    assert official_close(eod, KEY, "2026-11-24") is None


def _paper(tmp_path):
    p = tmp_path / "paper.db"
    c = st.connect(p)
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    pid = st.create_portfolio(c, "Momentum", D("500000"))
    tid = st.create_trade(c, pid, KEY)
    oid = st.place_order(c, tid, Side.BUY, OrderType.LIMIT, 10, D("1400.00"))
    with st._tx(c):
        c.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
                  " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (oid, tid, "BUY", "1400.00", 10, "seed", 0, T0, T0, T0))
    c.execute("UPDATE trades SET status='OPEN' WHERE id=?", (tid,))
    ss.set_stop(c, tid, sp.DAILY, D("1380"))
    c.close()
    return p, tid


def test_daily_wiring_breach_end_to_end(tmp_path):
    paper, tid = _paper(tmp_path)
    eod = tmp_path / "eod.db"
    c = sqlite3.connect(eod)
    c.execute("CREATE TABLE eod_bars (instrument_key TEXT, trade_date TEXT, close TEXT)")
    c.execute("INSERT INTO eod_bars VALUES (?,?,?)", (KEY, "2026-11-23", "1379.00"))
    c.commit(); c.close()
    res = run_daily_stops(paper, eod, KEY, "2026-11-23", T0)
    assert list(res.values()) == ["BREACHED"]  # the SL order is marked; the next open replaces it


def test_daily_wiring_no_bar_is_pending_not_substituted(tmp_path):
    paper, tid = _paper(tmp_path)
    res = run_daily_stops(paper, tmp_path / "eod.db", KEY, "2026-11-23", T0)  # no eod file yet
    assert list(res.values()) == ["PENDING_EOD_CONFIRMATION"]


# ---- quote wiring ----

def test_quote_triggers_intraday_stop_through_wiring(tmp_path):
    paper, tid = _paper(tmp_path)
    c = st.connect(paper)
    ss.set_stop(c, tid, sp.INTRADAY, D("1390"))   # replace the daily rule with an intraday one
    c.close()
    w = StopWiring(paper)
    snap = DepthSnapshot("s", KEY, T0, T0, (Level(D("1385"), 50),), (Level(D("1385.05"), 50),))
    hits = w.on_quote(KEY, T0, D("1389"), snap)
    assert len(hits) == 1  # the stop-loss sell is armed and fills on this same book


def test_wiring_collects_completed_candles(tmp_path):
    paper, _ = _paper(tmp_path)
    w = StopWiring(paper)
    w.on_quote(KEY, ms(10, 0), D("100"), None)
    w.on_quote(KEY, ms(10, 16), D("101"), None)
    assert len(w.completed) == 1 and w.completed[0].bucket_start_ms == ms(10, 0)
