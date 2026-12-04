"""Average fill price is computed by the backend on the order object (GET /orders, GET /orders/{id}).

Rule: quantity-weighted mean of execution prices, Decimal, 2 decimals, ROUND_HALF_UP.
Partial fills get the average over the quantity filled so far. No fills gives null.
"""

from decimal import Decimal as D

import pytest

from app import api
from tests.test_api import KEY, RELIANCE_1442, _depth_body, client  # noqa: F401  (fixture)


def _trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _order(client, tid, qty, limit="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": limit, "validity": "GTC"})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


def _add_fills(order_id, fills):
    """Insert executions directly so the prices are exact. fills: [(price_str, qty), ...]."""
    conn = api._conn()
    try:
        trade_id, = conn.execute("SELECT trade_id FROM orders WHERE id=?", (order_id,)).fetchone()
        for i, (price, qty) in enumerate(fills):
            conn.execute(
                "INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
                " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (order_id, trade_id, "BUY", price, qty, f"test-{order_id}-{i}", i, 0, 0, 0))
        conn.commit()
    finally:
        conn.close()


def _set_status(order_id, status, filled_qty):
    conn = api._conn()
    try:
        conn.execute("UPDATE orders SET status=?, filled_qty=? WHERE id=?", (status, filled_qty, order_id))
        conn.commit()
    finally:
        conn.close()


def _by_id(client, order_id):
    rows = client.get("/orders", params={"portfolio_id": _pf_id(client)}).json()
    return next(r for r in rows if r["id"] == order_id)


def _pf_id(client):
    return next(p["id"] for p in client.get("/portfolios").json() if p["name"] == "Momentum")


def test_single_fill_shows_price_to_two_decimals(client):
    oid = _order(client, _trade(client), 10)
    _add_fills(oid, [("353.8", 10)])
    _set_status(oid, "FILLED", 10)
    assert client.get(f"/orders/{oid}").json()["avg_fill_price"] == "353.80"
    assert _by_id(client, oid)["avg_fill_price"] == "353.80"


def test_multi_fill_is_quantity_weighted(client):
    oid = _order(client, _trade(client), 20)
    _add_fills(oid, [("353.75", 18), ("353.80", 2)])
    _set_status(oid, "FILLED", 20)
    # (353.75*18 + 353.80*2) / 20 = 353.7550 -> 353.76 (ROUND_HALF_UP)
    assert client.get(f"/orders/{oid}").json()["avg_fill_price"] == "353.76"


def test_rounding_half_up_not_bankers(client):
    oid = _order(client, _trade(client), 2)
    _add_fills(oid, [("1.00", 1), ("1.01", 1)])  # mean 1.005 -> 1.01 under HALF_UP
    _set_status(oid, "FILLED", 2)
    assert client.get(f"/orders/{oid}").json()["avg_fill_price"] == "1.01"


def test_partial_fill_shows_average_of_filled_quantity_only(client):
    oid = _order(client, _trade(client), 100)
    _add_fills(oid, [("1400.00", 30), ("1402.00", 20)])
    _set_status(oid, "PARTIALLY_FILLED", 50)
    o = client.get(f"/orders/{oid}").json()
    assert o["filled_qty"] == 50 and o["qty"] == 100
    # (1400*30 + 1402*20) / 50 = 1400.8
    assert o["avg_fill_price"] == "1400.80"
    assert _by_id(client, oid)["avg_fill_price"] == "1400.80"


def test_unfilled_order_has_null_average(client):
    oid = _order(client, _trade(client), 5)
    o = client.get(f"/orders/{oid}").json()
    assert o["avg_fill_price"] is None
    assert _by_id(client, oid)["avg_fill_price"] is None


def test_list_and_detail_agree_and_list_uses_one_fill_query(client, monkeypatch):
    tid = _trade(client)
    a = _order(client, tid, 10)
    b = _order(client, tid, 4)
    _add_fills(a, [("100.10", 6), ("100.40", 4)])
    _set_status(a, "FILLED", 10)
    _add_fills(b, [("99.99", 2)])
    _set_status(b, "PARTIALLY_FILLED", 2)

    pid = _pf_id(client)  # before the spy, so its own queries are not counted
    queries = []
    real_conn = api._conn

    class Spy:
        def __init__(self, c):
            self._c = c

        def execute(self, sql, *args, **kw):
            queries.append(sql)
            return self._c.execute(sql, *args, **kw)

        def __getattr__(self, name):
            return getattr(self._c, name)

    monkeypatch.setattr(api, "_conn", lambda: Spy(real_conn()))
    rows = client.get("/orders", params={"portfolio_id": pid}).json()
    fill_queries = [q for q in queries if "order_id IN" in q and "FROM executions" in q]
    assert len(fill_queries) == 1, "list must fetch fills in one query, not one per order"

    listed = {r["id"]: r["avg_fill_price"] for r in rows}
    # (100.10*6 + 100.40*4) / 10 = 100.22
    assert listed[a] == client.get(f"/orders/{a}").json()["avg_fill_price"] == "100.22"
    assert listed[b] == client.get(f"/orders/{b}").json()["avg_fill_price"] == "99.99"


def test_avg_helper_empty_and_zero_qty():
    assert api._avg_fill_price([]) is None
    assert api._avg_fill_price([("10.00", 0)]) is None
    assert api._avg_fill_price([("10.00", 3), ("11.00", 1)]) == "10.25"
