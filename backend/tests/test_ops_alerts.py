"""Ops items from the 4 Dec to-do: matcher alerts, exit-all freshness, multi-fill stop sizing,
and the expired-exit alert. Items 2, 3, 4 and 5.
"""

import sqlite3
import time
from decimal import Decimal as D

import pytest

from app import api
from app.engine import stops as sp
from app.engine.matching import DepthSnapshot, Level, OrderType, Side
from app.store import sell_legs as sl
from app.store import store as st
from tests.conftest import KEY, _depth_body
from tests.test_matching import RELIANCE_1442

TS = 1_800_000_000_000


# ---------- item 3: Exit All Now is refused on a stale feed ----------

def _trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _open_position(client, tid, qty=5, price="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": price, "validity": "GTC"})
    assert r.status_code == 200, r.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))


def test_exit_all_refused_when_feed_is_stale(client, monkeypatch):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    stop = client.post(f"/trades/{tid}/stops",
                       json={"kind": "INTRADAY_HARD", "stop_price": "1300"}).json()
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))  # a book is cached
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", 0)            # but the feed is silent
    r = client.post(f"/trades/{tid}/exit-all")
    assert r.status_code == 409 and "FEED_STALE" in r.json()["detail"]
    assert client.get(f"/orders/{stop['order_id']}").json()["status"] == "WAITING_TRIGGER"


# ---------- item 2: a failing order raises an alert and does not stop the others ----------

def test_matcher_failure_is_recorded_and_cleared(client, monkeypatch):
    tid = _trade(client)
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "100"}).json()["order_id"]
    real = st.apply_snapshot

    def boom(conn, order_id, snap):
        raise sqlite3.OperationalError("no such table: main.orders_old")

    monkeypatch.setattr(st, "apply_snapshot", boom)
    body = client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442)).json()
    assert body["results"][oid]["status"] == "ERROR"

    failures = client.get("/alerts").json()["matcher_failures"]
    assert [f["order_id"] for f in failures] == [oid]
    assert failures[0]["count"] == 1 and failures[0]["instrument_key"] == KEY
    assert "OperationalError" in failures[0]["error"]

    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get("/alerts").json()["matcher_failures"][0]["count"] == 2

    monkeypatch.setattr(st, "apply_snapshot", real)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get("/alerts").json()["matcher_failures"] == []


def test_one_failing_order_does_not_stop_the_next(client, monkeypatch):
    tid = _trade(client)
    bad = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "100"}).json()["order_id"]
    good = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                        "qty": 2, "limit_price": "1400"}).json()["order_id"]
    real = st.apply_snapshot

    def only_bad_fails(conn, order_id, snap):
        if order_id == bad:
            raise sqlite3.OperationalError("write path broken")
        return real(conn, order_id, snap)

    monkeypatch.setattr(st, "apply_snapshot", only_bad_fails)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get(f"/orders/{good}").json()["status"] == "FILLED"
    assert client.get(f"/orders/{bad}").json()["status"] == "PENDING"


def test_failure_writes_one_audit_row_not_one_per_tick(client, monkeypatch):
    tid = _trade(client)
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "100"}).json()["order_id"]

    def boom(conn, order_id, snap):
        raise sqlite3.OperationalError("write path broken")

    monkeypatch.setattr(st, "apply_snapshot", boom)
    for _ in range(3):
        client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    conn = st.connect(api._State.db_path)
    try:
        rows = conn.execute("SELECT detail FROM audit_log WHERE event='MATCH_FAILED' "
                            "AND entity_id=?", (oid,)).fetchall()
    finally:
        conn.close()
    assert len(rows) == 1 and "OperationalError" in rows[0][0]


def test_failure_is_dropped_once_the_order_is_no_longer_active(client, monkeypatch):
    tid = _trade(client)
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "100"}).json()["order_id"]

    def boom(conn, order_id, snap):
        raise sqlite3.OperationalError("write path broken")

    monkeypatch.setattr(st, "apply_snapshot", boom)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert [f["order_id"] for f in client.get("/alerts").json()["matcher_failures"]] == [oid]

    client.post(f"/orders/{oid}/cancel")
    assert client.get("/alerts").json()["matcher_failures"] == []


# ---------- item 5: an expired DAY sell leaves an alert until the shares are protected ----------

def _expire_all_day_orders():
    conn = st.connect(api._State.db_path)
    try:
        return st.expire_day_orders(conn, int(time.time() * 1000) + 60_000)
    finally:
        conn.close()


def test_expired_day_sell_is_an_alert_until_protected(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    sell = client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                        "qty": 3, "limit_price": "1500",
                                        "validity": "DAY"}).json()["order_id"]
    _expire_all_day_orders()

    body = client.get("/alerts").json()
    row = [a for a in body["expired_exits"] if a["order_id"] == sell][0]
    assert row["origin"] == "DAY_SELL" and row["unfilled_qty"] == 3 and row["open_qty"] == 5

    client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    assert client.get("/alerts").json()["expired_exits"] == []


def test_every_alert_row_carries_the_symbol(client):
    """The app shows symbols; a trade id is unreadable there."""
    tid = _trade(client)
    _open_position(client, tid, qty=5)          # held shares, no stop: an unprotected position
    body = client.get("/alerts").json()
    row = [a for a in body["unprotected_positions"] if a["trade_id"] == tid][0]
    assert row["symbol"] == "RELIANCE"
    assert row["open_qty"] == 5


def test_next_session_exit_expiry_is_labelled(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    sell = client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                        "qty": 5, "limit_price": "1500",
                                        "validity": "DAY"}).json()["order_id"]
    conn = st.connect(api._State.db_path)
    try:
        conn.execute("UPDATE orders SET parent_order_id = 'or_parent' WHERE id = ?", (sell,))
    finally:
        conn.close()
    _expire_all_day_orders()
    rows = client.get("/alerts").json()["expired_exits"]
    assert [r["origin"] for r in rows if r["order_id"] == sell] == ["NEXT_SESSION_EXIT"]


def test_an_expiry_from_an_earlier_cutoff_is_not_listed(client):
    """Today's expiries only: once the next cutoff passes, yesterday's alert is gone."""
    from datetime import datetime as _dt
    from app.feed import market_hours as mh

    tid = _trade(client)
    _open_position(client, tid, qty=5)
    sell = client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                        "qty": 3, "limit_price": "1500",
                                        "validity": "DAY"}).json()["order_id"]
    _expire_all_day_orders()
    assert sell in [r["order_id"] for r in client.get("/alerts").json()["expired_exits"]]

    cutoff_ms = int(mh.last_cutoff_before(_dt.now(mh.IST)).timestamp() * 1000)
    conn = st.connect(api._State.db_path)
    try:
        conn.execute("UPDATE orders SET updated_at_ms = ? WHERE id = ?",
                     (cutoff_ms - 3_600_000, sell))
    finally:
        conn.close()
    assert [r["order_id"] for r in client.get("/alerts").json()["expired_exits"]] == []


def test_feed_gap_drops_the_cached_book(client):
    tid = _trade(client)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))  # a usable book is cached
    api._forget_book(KEY)  # the reconnect hook does exactly this: frames were lost
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 1})
    assert r.status_code == 409 and "no usable order book" in r.json()["detail"]


# ---------- item 4: an auto-sized stop follows later fills ----------

def _store_trade(conn):
    pid = conn.execute("SELECT id FROM portfolios WHERE name='Momentum'").fetchone()
    if pid is None:
        pid = (st.create_portfolio(conn, "Momentum", D("500000")),)
    return st.create_trade(conn, pid[0], KEY)


def _book(sid, ask_qty):
    return DepthSnapshot(sid, KEY, TS, TS, (Level(D("1299"), 500),), (Level(D("1300"), ask_qty),))


def test_partial_fills_grow_an_auto_sized_stop(conn):
    tid = _store_trade(conn)
    buy = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 100, D("1400"))
    sl.set_stop(conn, tid, sp.INTRADAY, D("1200"), planned_entry=D("1350"))  # pending stop

    st.apply_snapshot(conn, buy, _book("s1", 40))
    armed = sl.active_sl(conn, tid)
    assert armed["qty"] == 40 and armed["qty_follows_fill"] == 1

    st.apply_snapshot(conn, buy, _book("s2", 60))
    assert conn.execute("SELECT status, filled_qty FROM orders WHERE id=?", (buy,)).fetchone()[0] == "FILLED"
    assert sl.active_sl(conn, tid)["qty"] == 100       # the later fill is protected too


def test_user_sized_stop_does_not_follow_later_fills(conn):
    tid = _store_trade(conn)
    first = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 100, D("1400"))
    st.apply_snapshot(conn, first, _book("s1", 100))
    res = sl.set_stop(conn, tid, sp.INTRADAY, D("1200"), qty=40)   # deliberate partial stop
    row = conn.execute("SELECT qty_follows_fill FROM orders WHERE id=?", (res["order_id"],)).fetchone()
    assert row[0] == 0

    second = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 50, D("1400"))
    st.apply_snapshot(conn, second, _book("s2", 50))
    assert sl.active_sl(conn, tid)["qty"] == 40


def test_editing_the_quantity_pins_the_stop(conn):
    tid = _store_trade(conn)
    first = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 100, D("1400"))
    st.apply_snapshot(conn, first, _book("s1", 100))
    oid = sl.set_stop(conn, tid, sp.INTRADAY, D("1200"))["order_id"]   # auto: qty 100
    sl.edit_sell(conn, oid, 60, kind="SL", sl_kind=sp.INTRADAY, trigger=D("1200"))

    second = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 50, D("1400"))
    st.apply_snapshot(conn, second, _book("s2", 50))
    assert sl.active_sl(conn, tid)["qty"] == 60


# ---------- migration ----------

def test_orders_gain_qty_follows_fill_on_a_legacy_database(tmp_path):
    db = tmp_path / "legacy.db"
    st.connect(db).close()
    raw = sqlite3.connect(db)
    raw.execute("ALTER TABLE orders DROP COLUMN qty_follows_fill")
    raw.commit()
    raw.close()
    st.reset_schema_cache()

    c = st.connect(db)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(orders)")}
        assert "qty_follows_fill" in cols
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        c.close()
