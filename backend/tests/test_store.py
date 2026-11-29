"""Store tests using the real RELIANCE depth snapshot (see test_matching.py)."""

import sqlite3
from decimal import Decimal

import pytest

from app.engine.matching import OrderType, Side
from app.store import store as st
from tests.test_matching import RELIANCE_1442

D = Decimal
KEY = "NSE_EQ|INE002A01018"


@pytest.fixture()
def conn(tmp_path):
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


@pytest.fixture()
def trade(conn):
    pid = st.create_portfolio(conn, "Momentum", D("500000"))
    return st.create_trade(conn, pid, KEY, setup="Breakout", thesis="test")


def _exec_count(conn, order_id):
    return conn.execute("SELECT COUNT(*) FROM executions WHERE order_id = ?", (order_id,)).fetchone()[0]


def test_market_buy_writes_one_execution_per_level(conn, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 1000, None)
    out = st.apply_snapshot(conn, oid, RELIANCE_1442)
    assert out["status"] == "FILLED"
    assert out["fills"] == 3
    assert _exec_count(conn, oid) == 3
    row = conn.execute("SELECT filled_qty, status FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["filled_qty"] == 1000 and row["status"] == "FILLED"


def test_same_snapshot_twice_is_a_noop(conn, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 1000, None)
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    second = st.apply_snapshot(conn, oid, RELIANCE_1442)
    assert second["note"] in ("duplicate snapshot", "order not active")
    assert _exec_count(conn, oid) == 3


def test_refused_book_does_not_cancel_market_order_or_mark_processed(conn, trade):
    from tests.test_matching import _book
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    crossed = _book([("1364.1", 100)], [("1364.0", 100)])
    out = st.apply_snapshot(conn, oid, crossed)
    assert out["fills"] == 0 and out["note"] == "BOOK_CROSSED"
    row = conn.execute("SELECT status, filled_qty FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["status"] == "PENDING" and row["filled_qty"] == 0
    assert _exec_count(conn, oid) == 0
    # A valid snapshot afterwards must still fill: the refused one was not marked processed.
    out = st.apply_snapshot(conn, oid, RELIANCE_1442)
    assert out["status"] == "FILLED" and out["fills"] == 1  # 100 fits in the best ask (307)


def test_market_remainder_is_cancelled_not_pending(conn, trade):
    total_asks = sum(l.qty for l in RELIANCE_1442.asks)
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, total_asks + 50, None)
    out = st.apply_snapshot(conn, oid, RELIANCE_1442)
    row = conn.execute("SELECT status, filled_qty, reason FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["status"] == "CANCELLED"
    assert row["filled_qty"] == total_asks
    assert out["filled_qty"] == total_asks


def test_limit_partial_stays_open(conn, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.LIMIT, 1000, D("1367.9"))
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    row = conn.execute("SELECT status, filled_qty FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["status"] == "PARTIALLY_FILLED"
    assert row["filled_qty"] == 947


def test_executions_are_append_only(conn, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE executions SET qty = 1 WHERE order_id = ?", (oid,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM executions WHERE order_id = ?", (oid,))


def test_audit_log_is_append_only(conn, trade):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM audit_log")


def test_failed_transaction_rolls_back_everything(conn, trade, monkeypatch):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 1000, None)

    real_audit = st._audit
    calls = {"n": 0}

    def boom(c, event, entity_id, detail):
        if event == "SNAPSHOT_APPLIED":
            calls["n"] += 1
            raise RuntimeError("simulated crash after executions written")
        return real_audit(c, event, entity_id, detail)

    monkeypatch.setattr(st, "_audit", boom)
    with pytest.raises(RuntimeError):
        st.apply_snapshot(conn, oid, RELIANCE_1442)
    monkeypatch.setattr(st, "_audit", real_audit)

    assert _exec_count(conn, oid) == 0
    row = conn.execute("SELECT status, filled_qty FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["status"] == "PENDING" and row["filled_qty"] == 0
    # The snapshot was not marked processed either, so a retry is allowed.
    assert conn.execute(
        "SELECT COUNT(*) FROM processed_snapshots WHERE order_id = ?", (oid,)
    ).fetchone()[0] == 0


def test_limit_order_idempotent_across_restart(tmp_path):
    path = tmp_path / "restart.db"
    c1 = st.connect(path)
    st.register_instrument(c1, KEY, "NSE", "RELIANCE", D("0.05"))
    pid = st.create_portfolio(c1, "Value", D("500000"))
    tid = st.create_trade(c1, pid, KEY)
    oid = st.place_order(c1, tid, Side.BUY, OrderType.LIMIT, 1000, D("1367.9"))
    st.apply_snapshot(c1, oid, RELIANCE_1442)
    c1.close()

    c2 = st.connect(path)  # simulated restart
    again = st.apply_snapshot(c2, oid, RELIANCE_1442)
    assert again["note"] == "duplicate snapshot"
    assert _exec_count(c2, oid) == 2
    c2.close()
