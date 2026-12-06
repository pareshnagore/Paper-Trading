"""Protection on trade reads, and realised P&L on the portfolio readout.

The order-edit sheet needs the trade's stop (including one set before the entry fills), and the
Analytics screen needs the portfolio's realised figure.
"""

from decimal import Decimal as D

from app import api
from tests.test_api import KEY, RELIANCE_1442, _depth_body, client  # noqa: F401  (fixture)


def _trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _open_position(client, tid, qty=5, price="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": price, "validity": "GTC"})
    assert r.status_code == 200, r.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))


def test_orders_carry_the_pending_stop_before_the_fill(client):
    tid = _trade(client)
    client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                 "qty": 10, "limit_price": "1400", "validity": "GTC"})
    client.post(f"/trades/{tid}/stops",
                json={"kind": "INTRADAY_HARD", "stop_price": "1300", "planned_entry": "1400"})
    rows = client.get("/orders", params={"trade_id": tid}).json()
    assert rows and all(r["stop"]["state"] == "PENDING_ENTRY" for r in rows)
    assert all(r["stop"]["trigger_price"] == "1300" for r in rows)


def test_orders_and_trade_carry_the_active_stop_after_the_fill(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    row = client.get("/orders", params={"trade_id": tid}).json()[0]
    assert row["stop"]["state"] == "ORDER" and row["stop"]["status"] == "WAITING_TRIGGER"
    assert client.get(f"/trades/{tid}").json()["stop"]["trigger_price"] == "1300"


def test_stop_is_null_when_nothing_protects_the_trade(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    assert client.get("/orders", params={"trade_id": tid}).json()[0]["stop"] is None
    assert client.get(f"/trades/{tid}").json()["stop"] is None


def test_readout_realised_matches_the_closed_trade(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.post(f"/trades/{tid}/exit-all").status_code == 200

    trade = [t for t in client.get("/trades", params={"portfolio_id": _pid(client, "Momentum")}).json()
             if t["trade_id"] == tid][0]
    assert trade["status"] == "CLOSED"
    readout = client.get(f"/portfolios/{_pid(client, 'Momentum')}/readout").json()
    # Both are money to 2 decimals: the readout is quantised for display.
    assert D(readout["realised_gross"]) == D(trade["realised_gross"]).quantize(D("0.01"))
    assert len(readout["realised_gross"].split(".")[1]) == 2  # display scale, not the raw sum


def test_readout_realised_is_zero_without_sells(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    readout = client.get(f"/portfolios/{_pid(client, 'Momentum')}/readout").json()
    assert D(readout["realised_gross"]) == D("0")


def _pid(client, name):
    return [p for p in client.get("/portfolios").json() if p["name"] == name][0]["id"]
