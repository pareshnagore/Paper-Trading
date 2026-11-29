"""Edit an unfilled pending order: qty, limit, validity. Cash re-checked; fills block edits."""

from decimal import Decimal

from tests.test_api import KEY, client  # noqa: F401  (fixture)


def _trade(client, portfolio="Momentum"):
    return client.post("/trades", json={"portfolio": portfolio, "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _buy(client, trade, qty=10, limit="1000", validity="GTC"):
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": limit, "validity": validity})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


def test_edit_changes_qty_limit_and_validity(client):
    oid = _buy(client, _trade(client))
    r = client.patch(f"/orders/{oid}", json={"qty": 20, "limit_price": "990", "validity": "DAY"})
    assert r.status_code == 200, r.text
    o = client.get(f"/orders/{oid}").json()
    assert (o["qty"], o["limit_price"], o["validity"], o["status"]) == (20, "990", "DAY", "PENDING")


def test_edit_is_audited(client):
    oid = _buy(client, _trade(client))
    client.patch(f"/orders/{oid}", json={"qty": 5, "limit_price": "995", "validity": "GTC"})
    from app import api
    c = api._conn()
    try:
        rows = c.execute("SELECT detail FROM audit_log WHERE event='ORDER_EDITED' "
                         "AND entity_id=?", (oid,)).fetchall()
    finally:
        c.close()
    assert len(rows) == 1 and "qty 10->5" in rows[0][0]


def test_edit_rechecks_cash(client):
    # Momentum starts with 500000 cash; 600 x 1000 needs 600000.
    oid = _buy(client, _trade(client), qty=10, limit="1000")
    r = client.patch(f"/orders/{oid}", json={"qty": 600, "limit_price": "1000", "validity": "GTC"})
    assert r.status_code == 422 and "insufficient" in r.json()["detail"]
    assert client.get(f"/orders/{oid}").json()["qty"] == 10  # unchanged


def test_edit_does_not_double_count_its_own_reservation(client):
    # 500 x 1000 = 500000 exactly: the order's own 10 x 1000 must not block its own edit.
    oid = _buy(client, _trade(client), qty=10, limit="1000")
    r = client.patch(f"/orders/{oid}", json={"qty": 500, "limit_price": "1000", "validity": "GTC"})
    assert r.status_code == 200, r.text


def test_edit_refused_after_cancel(client):
    oid = _buy(client, _trade(client))
    client.post(f"/orders/{oid}/cancel")
    r = client.patch(f"/orders/{oid}", json={"qty": 5, "limit_price": "990", "validity": "GTC"})
    assert r.status_code == 409


def test_edit_unknown_order_is_404(client):
    r = client.patch("/orders/or_nope", json={"qty": 5, "limit_price": "990", "validity": "GTC"})
    assert r.status_code == 404


def test_edit_requires_limit_price(client):
    oid = _buy(client, _trade(client))
    r = client.patch(f"/orders/{oid}", json={"qty": 5, "validity": "GTC"})
    assert r.status_code == 422


def test_edit_rejects_bad_validity(client):
    oid = _buy(client, _trade(client))
    r = client.patch(f"/orders/{oid}", json={"qty": 5, "limit_price": "990", "validity": "IOC"})
    assert r.status_code == 409
