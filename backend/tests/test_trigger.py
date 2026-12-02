"""BUY trigger orders (decided 23 Nov 2026).

Rules: trigger basis is LTP; limit must be at or above trigger; stored WAITING_TRIGGER with no
cash reserved; activates when LTP >= trigger, then acts as a LIMIT BUY; a DAY trigger still
waiting at the 15:30 cutoff is cancelled (EXPIRED).
"""

from datetime import datetime
from decimal import Decimal

import pytest

from app import api
from app.engine.matching import OrderType, Side
from app.store import ledger as L
from app.store import store as st
from tests.test_api import KEY, client  # noqa: F401  (fixture)

D = Decimal


def _trade(client, portfolio="Momentum"):
    return client.post("/trades", json={"portfolio": portfolio, "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _trigger(client, trade, limit="1400", trig="1390", qty=10, validity="GTC"):
    return client.post("/orders/trigger", json={"trade_id": trade, "qty": qty,
                                                "limit_price": limit, "trigger_price": trig,
                                                "validity": validity})


def _status(client, oid):
    return client.get(f"/orders/{oid}").json()["status"]


# ---------- placement rules ----------

def test_trigger_stored_waiting_and_reserves_no_cash(client):
    trade = _trade(client)
    r = _trigger(client, trade)
    assert r.status_code == 200, r.text
    oid = r.json()["order_id"]
    assert _status(client, oid) == "WAITING_TRIGGER"
    # no cash reserved while waiting: a full-cash buy still fits
    conn = api._conn()
    try:
        pf = conn.execute("SELECT portfolio_id FROM trades WHERE id=?", (trade,)).fetchone()[0]
        assert L.reserved_cash(conn, pf) == D("0")
    finally:
        conn.close()


def test_limit_below_trigger_is_refused(client):
    r = _trigger(client, _trade(client), limit="1385", trig="1390")
    assert r.status_code == 422 and "at or above the trigger" in r.json()["detail"]


def test_limit_equal_to_trigger_is_allowed(client):
    assert _trigger(client, _trade(client), limit="1390", trig="1390").status_code == 200


def test_trigger_must_be_positive(client):
    assert _trigger(client, _trade(client), limit="0", trig="0").status_code == 422


def test_bad_validity_refused(client):
    assert _trigger(client, _trade(client), validity="IOC").status_code == 422


# ---------- activation on LTP ----------

def test_below_trigger_does_not_activate(client):
    oid = _trigger(client, _trade(client), trig="1390").json()["order_id"]
    conn = api._conn()
    try:
        assert st.activate_triggers(conn, KEY, D("1389.95")) == []
    finally:
        conn.close()
    assert _status(client, oid) == "WAITING_TRIGGER"


def test_at_trigger_activates_to_pending(client):
    oid = _trigger(client, _trade(client), trig="1390").json()["order_id"]
    conn = api._conn()
    try:
        assert st.activate_triggers(conn, KEY, D("1390")) == [oid]
    finally:
        conn.close()
    assert _status(client, oid) == "PENDING"


def test_activation_is_idempotent(client):
    oid = _trigger(client, _trade(client), trig="1390").json()["order_id"]
    conn = api._conn()
    try:
        assert st.activate_triggers(conn, KEY, D("1395")) == [oid]
        assert st.activate_triggers(conn, KEY, D("1400")) == []  # already PENDING
    finally:
        conn.close()
    assert _status(client, oid) == "PENDING"


def test_activation_only_for_its_instrument(client):
    oid = _trigger(client, _trade(client), trig="1390").json()["order_id"]
    conn = api._conn()
    try:
        assert st.activate_triggers(conn, "NSE_EQ|OTHER", D("2000")) == []
    finally:
        conn.close()
    assert _status(client, oid) == "WAITING_TRIGGER"


def test_activation_rejects_when_cash_insufficient(client):
    # Momentum has 500000. Two triggers: the first reserves cash only once active, so both can
    # wait. Activating both at 1400 x 400 each (1,120,000) must reject the second.
    t = _trade(client)
    a = _trigger(client, t, limit="1400", trig="1390", qty=200).json()["order_id"]
    b = _trigger(client, t, limit="1400", trig="1390", qty=200).json()["order_id"]
    conn = api._conn()
    try:
        act = st.activate_triggers(conn, KEY, D("1395"))
    finally:
        conn.close()
    assert len(act) == 1  # first fits (280000), second would need 560000 total > 500000
    statuses = {_status(client, a), _status(client, b)}
    assert statuses == {"PENDING", "REJECTED"}
    rej = a if _status(client, a) == "REJECTED" else b
    assert "TRIGGER_CASH" in client.get(f"/orders/{rej}").json()["reason"]


def test_trigger_then_fills_through_matcher(client):
    """Full path: trigger waits, LTP crosses it, the order becomes a limit buy and fills
    against the real RELIANCE book (test_matching snapshot, ask 1400-ish)."""
    from tests.test_api import _depth_body
    from tests.test_matching import RELIANCE_1442
    oid = _trigger(client, _trade(client), limit="1400", trig="1390", qty=10).json()["order_id"]
    conn = api._conn()
    try:
        st.activate_triggers(conn, KEY, D("1390"))
    finally:
        conn.close()
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get(f"/orders/{oid}").json()["status"] == "FILLED"


# ---------- cutoff ----------

def test_waiting_day_trigger_expires_at_cutoff(client):
    t = _trade(client)
    day = _trigger(client, t, validity="DAY").json()["order_id"]
    gtc = _trigger(client, t, validity="GTC").json()["order_id"]
    conn = api._conn()
    try:
        cutoff_ms = int(datetime(2099, 1, 1).timestamp() * 1000)
        expired = st.expire_day_orders(conn, cutoff_ms)
    finally:
        conn.close()
    assert day in expired and gtc not in expired
    assert _status(client, day) == "EXPIRED"
    assert _status(client, gtc) == "WAITING_TRIGGER"


def test_trigger_placement_is_audited(client):
    oid = _trigger(client, _trade(client)).json()["order_id"]
    conn = api._conn()
    try:
        n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE event='TRIGGER_PLACED' "
                         "AND entity_id=?", (oid,)).fetchone()[0]
    finally:
        conn.close()
    assert n == 1


def test_waiting_sell_stop_does_not_block_buy_triggers(client):
    """A waiting SELL stop-loss has no limit price. It must be ignored by BUY activation,
    not raise on Decimal(None) and stop the loop before the BUY trigger is reached."""
    buy = _trigger(client, _trade(client), trig="1390").json()["order_id"]
    sell_trade = _trade(client)
    conn = api._conn()
    try:
        conn.execute(
            "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity,"
            " status, filled_qty, reason, created_at_ms, updated_at_ms, trigger_price, sl_kind)"
            " VALUES ('or_sellstop', ?, 'SELL', 'MARKET', 5, NULL, 'GTC', 'WAITING_TRIGGER', 0,"
            " NULL, 0, 0, '1380', 'CANDLE15_CLOSE')", (sell_trade,))
        conn.commit()
        assert st.activate_triggers(conn, KEY, D("1395")) == [buy]
    finally:
        conn.close()
    assert _status(client, buy) == "PENDING"
    assert _status(client, "or_sellstop") == "WAITING_TRIGGER"
