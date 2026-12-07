"""EOD collector tests. Fixtures are real historical-days rows for RELIANCE
(fetched 2026-11-18), not invented numbers."""

import sqlite3

import pytest

from app.eod import collector as col
from tests.conftest import KEY

# Real rows from Upstox historical days endpoint, fetched 2026-11-18 ~11:20 IST.
REAL_BODY = {"status": "success", "data": {"candles": [
    ["2026-11-17T00:00:00+05:30", 1339.0, 1374.0, 1335.0, 1367.0, 15905595, 0],
    ["2026-11-16T00:00:00+05:30", 1339.7, 1347.3, 1333.8, 1344.8, 7653528, 0],
]}}


@pytest.fixture()
def conn(tmp_path):
    c = col.connect(tmp_path / "eod.db")
    yield c
    c.close()


def test_find_and_validate_real_candle():
    row = col.find_candle(REAL_BODY, "2026-11-17")
    bar = col.validate(row, "2026-11-17")
    assert str(bar.close) == "1367.0" and bar.volume == 15905595


def test_missing_date_returns_none_not_previous_day():
    assert col.find_candle(REAL_BODY, "2026-11-18") is None


def test_date_mismatch_rejected():
    with pytest.raises(ValueError):
        col.validate(REAL_BODY["data"]["candles"][1], "2026-11-17")


def test_inconsistent_ohlc_rejected():
    bad = ["2026-11-17T00:00:00+05:30", 1339.0, 1330.0, 1335.0, 1367.0, 10, 0]  # high < close
    with pytest.raises(ValueError):
        col.validate(bad, "2026-11-17")


def test_negative_volume_rejected():
    bad = ["2026-11-17T00:00:00+05:30", 1339.0, 1374.0, 1335.0, 1367.0, -1, 0]
    with pytest.raises(ValueError):
        col.validate(bad, "2026-11-17")


def test_duplicate_candles_for_date_rejected():
    body = {"data": {"candles": [REAL_BODY["data"]["candles"][0]] * 2}}
    with pytest.raises(ValueError):
        col.find_candle(body, "2026-11-17")


def test_store_then_unchanged_then_conflict(conn):
    bar = col.validate(REAL_BODY["data"]["candles"][0], "2026-11-17")
    assert col.store(conn, KEY, bar) == "SAVED"
    assert col.store(conn, KEY, bar) == "UNCHANGED"
    changed = col.Bar("2026-11-17", bar.open, bar.high, bar.low, bar.close + 1, bar.volume, bar.raw)
    assert col.store(conn, KEY, changed) == "CONFLICT"
    # stored value is untouched by the conflict
    close = conn.execute("SELECT close FROM eod_bars WHERE instrument_key=?", (KEY,)).fetchone()[0]
    assert close == "1367.0"
    statuses = [r[0] for r in conn.execute("SELECT status FROM eod_runs ORDER BY id")]
    assert statuses == ["SAVED", "UNCHANGED", "CONFLICT"]


def test_stored_bars_are_append_only(conn):
    bar = col.validate(REAL_BODY["data"]["candles"][0], "2026-11-17")
    col.store(conn, KEY, bar)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE eod_bars SET close='1' WHERE instrument_key=?", (KEY,))


def test_collect_missing_never_substitutes(conn):
    res = col.collect(conn, [KEY], "2026-11-18", "t",
                      fetch=lambda k, d, t: REAL_BODY)
    assert res[KEY] == "MISSING"
    assert conn.execute("SELECT COUNT(*) FROM eod_bars").fetchone()[0] == 0
    assert conn.execute("SELECT status FROM eod_runs").fetchone()[0] == "MISSING"


def test_collect_saves_real_candle(conn):
    res = col.collect(conn, [KEY], "2026-11-17", "t", fetch=lambda k, d, t: REAL_BODY)
    assert res[KEY] == "SAVED"


def test_collect_records_network_error_without_data(conn):
    def boom(k, d, t):
        raise ConnectionError("down")
    res = col.collect(conn, [KEY], "2026-11-17", "t", fetch=boom)
    assert res[KEY] == "ERROR"
    assert conn.execute("SELECT COUNT(*) FROM eod_bars").fetchone()[0] == 0
