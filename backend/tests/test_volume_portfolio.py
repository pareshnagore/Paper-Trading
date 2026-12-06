"""The Volume (scan) portfolio: five slots, and held symbols kept subscribed.

The cap is a rule on the portfolio row (`max_positions`), not a name check in code.
"""

import sqlite3
import time
from decimal import Decimal as D

from app import api
from app.store import store as st
from tests.test_api import KEY, RELIANCE_1442, _depth_body, client  # noqa: F401  (fixture)


def _body(portfolio="Volume"):
    return {"portfolio": portfolio, "instrument_key": KEY, "symbol": "RELIANCE"}


def _open_position(client, portfolio="Volume"):
    r = client.post("/trades", json=_body(portfolio))
    assert r.status_code == 200, r.text
    tid = r.json()["trade_id"]
    o = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 1, "limit_price": "1400", "validity": "GTC"})
    assert o.status_code == 200, o.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get(f"/trades/{tid}").json()["open_qty"] == 1
    return tid


def test_five_positions_then_the_sixth_is_refused(client):
    for _ in range(5):
        _open_position(client)
    r = client.post("/trades", json=_body())
    assert r.status_code == 409 and "5 of 5" in r.json()["detail"]


def test_other_portfolios_have_no_cap(client):
    for _ in range(6):
        _open_position(client, portfolio="Momentum")
    assert client.post("/trades", json=_body("Momentum")).status_code == 200


def test_buying_more_of_an_existing_trade_is_allowed(client):
    tids = [_open_position(client) for _ in range(5)]
    r = client.post("/orders", json={"trade_id": tids[0], "side": "BUY", "order_type": "LIMIT",
                                     "qty": 1, "limit_price": "1400", "validity": "GTC"})
    assert r.status_code == 200, r.text


def test_abandoned_trades_do_not_consume_a_slot(client):
    for _ in range(7):
        assert client.post("/trades", json=_body()).status_code == 200


def test_a_working_buy_reserves_its_slot(client):
    for _ in range(4):
        _open_position(client)
    r = client.post("/trades", json=_body())      # fifth: order placed, not filled
    assert r.status_code == 200
    client.post("/orders", json={"trade_id": r.json()["trade_id"], "side": "BUY",
                                "order_type": "LIMIT", "qty": 1, "limit_price": "100",
                                "validity": "GTC"})
    refused = client.post("/trades", json=_body())
    assert refused.status_code == 409


def test_exiting_frees_the_slot(client):
    tids = [_open_position(client) for _ in range(5)]
    assert client.post(f"/trades/{tids[0]}/exit-all").status_code == 200
    assert client.post("/trades", json=_body()).status_code == 200


def test_readout_reports_slots(client):
    for _ in range(2):
        _open_position(client)
    pid = [p for p in client.get("/portfolios").json() if p["name"] == "Volume"][0]["id"]
    readout = client.get(f"/portfolios/{pid}/readout").json()
    assert readout["slots_used"] == 2 and readout["slots_limit"] == 5

    momentum = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]["id"]
    assert client.get(f"/portfolios/{momentum}/readout").json()["slots_limit"] is None


def test_watchlist_keys_include_a_held_symbol_that_left_every_list(client):
    tid = _open_position(client, portfolio="Momentum")   # RELIANCE is in no watchlist here
    assert client.get("/trades", params={"portfolio_id": _pid(client, "Momentum")}).json()
    keys = api._watchlist_keys()
    assert KEY in keys, "a held position must stay subscribed across a backend restart"
    # and it is not there merely because an order is working
    client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                "qty": 1, "limit_price": "1500", "validity": "GTC"})
    assert KEY in api._watchlist_keys()


def _pid(client, name):
    return [p for p in client.get("/portfolios").json() if p["name"] == name][0]["id"]


def test_max_positions_column_is_added_to_a_legacy_database(tmp_path):
    db = tmp_path / "legacy.db"
    st.connect(db).close()
    raw = sqlite3.connect(db)
    raw.execute("ALTER TABLE portfolios DROP COLUMN max_positions")
    raw.commit()
    raw.close()

    c = st.connect(db)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(portfolios)")}
        assert "max_positions" in cols
    finally:
        c.close()
