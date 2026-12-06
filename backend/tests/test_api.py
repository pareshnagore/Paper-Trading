"""End-to-end API tests with FastAPI's TestClient and a temporary database."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import api
from tests.test_matching import RELIANCE_1442

KEY = "NSE_EQ|INE002A01018"
TOKEN = "x" * 40  # fake token, used only to verify it is never persisted


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api._State, "db_path", tmp_path / "paper.db")
    monkeypatch.setattr(api._State, "token", None)
    monkeypatch.setattr(api._State, "runner", None)
    # Never open a real feed connection in tests: the runner is replaced by a stub.
    class _NoFeed:
        def __init__(self, *a, **k): pass
        def start(self): pass
    monkeypatch.setattr(api, "FeedRunner", _NoFeed)
    # Feed is alive for these tests; freshness gate has its own tests in test_feed_freshness.py.
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000))
    api.reset_match_failures()  # the match-failure registry outlives a test in a shared process
    with TestClient(api.app) as c:  # runs startup -> creates 3 portfolios
        yield c


def _depth_body(snap):
    return {
        "snapshot_id": snap.snapshot_id,
        "exchange_ts_ms": snap.exchange_ts_ms,
        "receive_ts_ms": snap.receive_ts_ms,
        "bids": [(str(l.price), l.qty) for l in snap.bids],
        "asks": [(str(l.price), l.qty) for l in snap.asks],
    }


def test_four_portfolios_created_at_startup(client):
    rows = client.get("/portfolios").json()
    assert [p["name"] for p in rows] == ["Momentum", "Swing", "Value", "Volume"]
    for p in rows:
        assert p["cash"] == "500000"
        # Only the scan list carries a slot cap.
        assert p["max_positions"] == (5 if p["name"] == "Volume" else None)


def test_token_is_held_in_memory_and_not_on_disk(client, tmp_path):
    r = client.post("/session/token", json={"token": TOKEN})
    assert r.status_code == 200
    assert TOKEN not in r.text
    assert client.get("/session/status").json() == {"token_set": True}
    # nothing written to the DB or any file under tmp_path contains the token
    for f in tmp_path.rglob("*"):
        if f.is_file():
            assert TOKEN.encode() not in f.read_bytes(), f


def test_full_limit_buy_flow(client):
    trade = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    order = client.post("/orders", json={"trade_id": trade, "side": "BUY",
                                         "order_type": "LIMIT", "qty": 100,
                                         "limit_price": "1400"}).json()["order_id"]
    # depth update: best ask 1367.5 @ fill size, so the 1400 limit crosses
    r = client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442)).json()
    assert r["orders_checked"] == 1

    o = client.get(f"/orders/{order}").json()
    assert o["status"] == "FILLED" and o["filled_qty"] == 100
    assert o["fills"] and all(f["qty"] > 0 for f in o["fills"])

    t = client.get(f"/trades/{trade}").json()
    assert t["open_qty"] == 100
    cost = sum(float(f["price"]) * f["qty"] for f in o["fills"])
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    # Cash is net: the broker's charges come out of the account too.
    assert float(pf["charges"]) > 0
    assert float(pf["cash"]) == pytest.approx(500000 - cost - float(pf["charges"]), abs=0.01)


def test_buy_refused_when_cash_insufficient(client):
    trade = client.post("/trades", json={"portfolio": "Value", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 1000, "limit_price": "2000"})
    assert r.status_code == 422 and "insufficient free cash" in r.json()["detail"]


def test_sell_refused_without_position(client):
    trade = client.post("/trades", json={"portfolio": "Swing", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    r = client.post("/orders", json={"trade_id": trade, "side": "SELL", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1400"})
    assert r.status_code == 422 and "exceeds free position" in r.json()["detail"]


def test_unknown_portfolio_404(client):
    r = client.post("/trades", json={"portfolio": "Nope", "instrument_key": KEY, "symbol": "X"})
    assert r.status_code == 404


def test_bad_decimal_400(client):
    trade = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 1, "limit_price": "abc"})
    assert r.status_code == 400


def test_same_depth_twice_is_idempotent(client):
    trade = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    order = client.post("/orders", json={"trade_id": trade, "side": "BUY",
                                         "order_type": "LIMIT", "qty": 100,
                                         "limit_price": "1400"}).json()["order_id"]
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    o = client.get(f"/orders/{order}").json()
    assert o["filled_qty"] == 100  # not 200


def test_crossed_book_refused_no_fills(client):
    trade = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    order = client.post("/orders", json={"trade_id": trade, "side": "BUY",
                                         "order_type": "LIMIT", "qty": 100,
                                         "limit_price": "1400"}).json()["order_id"]
    crossed = _depth_body(RELIANCE_1442)
    crossed["bids"] = [["1400.0", 100]]
    crossed["asks"] = [["1399.0", 100]]
    client.post(f"/snapshots/{KEY}", json=crossed)
    o = client.get(f"/orders/{order}").json()
    assert o["filled_qty"] == 0 and o["status"] == "PENDING"
