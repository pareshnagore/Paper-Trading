"""EOD intraday job: final-window gate, source label, no substitution, date check."""

from datetime import datetime, timedelta

import pytest

from app.eod import collector as col
from app.eod import intraday_job as ij
from app.feed import market_hours as mh
from tests.conftest import KEY

TRADE = "2026-11-23"  # Monday, trading day

# Candle dated the trade date, as the intraday endpoint returns it.
INTRADAY_BODY = {"status": "success", "data": {"candles": [
    ["2026-11-23T00:00:00+05:30", 1370.0, 1373.0, 1354.0, 1356.6, 8422634, 0],
]}}


@pytest.fixture()
def conn(tmp_path):
    c = col.connect(tmp_path / "eod.db")
    yield c
    c.close()


def at(hh, mm, day=23):
    return datetime(2026, 11, day, hh, mm, tzinfo=mh.IST)


def test_before_close_refuses_and_stores_nothing(conn):
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(15, 29),
                              fetch=lambda k, d, t: INTRADAY_BODY)
    assert res[KEY] == "MISSING"
    assert conn.execute("SELECT COUNT(*) FROM eod_bars").fetchone()[0] == 0


def test_after_close_same_day_stores_final_with_intraday_source(conn):
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30),
                              fetch=lambda k, d, t: INTRADAY_BODY)
    assert res[KEY] == "SAVED"
    src, close = conn.execute("SELECT source, close FROM eod_bars").fetchone()
    assert src == ij.SOURCE and close == "1356.6"


def test_next_day_run_for_old_date_is_refused(conn):
    # Running on 24 Nov for the 23 Nov date is not the final window for that date.
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30, day=24),
                              fetch=lambda k, d, t: INTRADAY_BODY)
    assert res[KEY] == "MISSING"
    assert conn.execute("SELECT COUNT(*) FROM eod_bars").fetchone()[0] == 0


def test_missing_candle_never_substitutes(conn):
    other = {"data": {"candles": [["2026-11-20T00:00:00+05:30", 1, 2, 1, 2, 5, 0]]}}
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30),
                              fetch=lambda k, d, t: other)
    assert res[KEY] == "MISSING"
    assert conn.execute("SELECT COUNT(*) FROM eod_bars").fetchone()[0] == 0


def test_rerun_same_values_is_unchanged(conn):
    f = lambda k, d, t: INTRADAY_BODY
    ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30), fetch=f)
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 45), fetch=f)
    assert res[KEY] == "UNCHANGED"


def test_changed_value_is_conflict_not_overwrite(conn):
    ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30),
                        fetch=lambda k, d, t: INTRADAY_BODY)
    changed = {"data": {"candles": [["2026-11-23T00:00:00+05:30", 1370, 1373, 1354, 1357.0, 8422634, 0]]}}
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 45),
                              fetch=lambda k, d, t: changed)
    assert res[KEY] == "CONFLICT"
    assert conn.execute("SELECT close FROM eod_bars").fetchone()[0] == "1356.6"


def test_network_error_records_error(conn):
    def boom(k, d, t):
        raise ConnectionError("down")
    res = ij.collect_intraday(conn, [KEY], TRADE, "t", now=at(16, 30), fetch=boom)
    assert res[KEY] == "ERROR"


def test_historical_path_still_labelled_historical(conn):
    hist = {"data": {"candles": [["2026-11-23T00:00:00+05:30", 1370, 1373, 1354, 1356.6, 1, 0]]}}
    col.collect(conn, [KEY], TRADE, "t", fetch=lambda k, d, t: hist)
    assert conn.execute("SELECT source FROM eod_bars").fetchone()[0] == col.SOURCE
