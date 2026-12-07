"""API tests for sell legs: Exit All Now, sell placement and edits, and the unprotected alert."""

from decimal import Decimal as D

from app import api
from tests.conftest import KEY, _depth_body
from tests.test_matching import RELIANCE_1442


def _trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _open_position(client, tid, qty=5, price="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": price, "validity": "GTC"})
    assert r.status_code == 200, r.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))


def test_exit_all_refused_without_position(client):
    tid = _trade(client)
    assert client.post(f"/trades/{tid}/exit-all").status_code == 409


def test_exit_all_without_book_cancels_nothing(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    stop = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"}).json()
    api._last_book.clear()
    r = client.post(f"/trades/{tid}/exit-all")
    assert r.status_code == 409 and "nothing cancelled" in r.json()["detail"]
    row = client.get(f"/orders/{stop['order_id']}").json()
    assert row["status"] == "WAITING_TRIGGER"  # the stop is still armed


def test_exit_all_cancels_stop_and_sells_with_book(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    stop = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"}).json()
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))  # a usable book in memory
    r = client.post(f"/trades/{tid}/exit-all")
    assert r.status_code == 200, r.text
    body = r.json()
    assert stop["order_id"] in body["cancelled"]
    assert body["qty"] == 5
    assert client.get(f"/orders/{stop['order_id']}").json()["status"] == "CANCELLED"


def test_sell_limit_placed_within_free_shares_and_refused_beyond(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    ok = client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                      "qty": 5, "limit_price": "1500"})
    assert ok.status_code == 200, ok.text
    over = client.post("/orders", json={"trade_id": tid, "side": "SELL", "order_type": "LIMIT",
                                        "qty": 1, "limit_price": "1500"})
    assert over.status_code == 422 and "exceeds free position" in over.json()["detail"]


def test_market_buy_refused_without_book(client):
    tid = _trade(client)
    api._last_book.clear()
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 1})
    assert r.status_code == 409 and "no usable order book" in r.json()["detail"]


def test_market_buy_fills_at_asks_and_position_opens(client):
    tid = _trade(client)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))  # usable book in memory
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "FILLED" and body["filled_qty"] == 5
    assert D(body["avg_price"]) == D("1367.8")  # best ask, depth 307 covers 5
    assert client.get(f"/trades/{tid}").json()["open_qty"] == 5


def test_market_buy_refused_when_cash_cannot_cover_fills(client):
    tid = _trade(client)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    # Momentum has 500000; 1000 shares at ~1368 walks several levels and costs over 1,368,000.
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 1000})
    assert r.status_code == 422 and "insufficient free cash" in r.json()["detail"]
    assert client.get(f"/trades/{tid}").json()["open_qty"] == 0  # nothing stored or filled


def test_market_buy_unfilled_remainder_is_cancelled_not_left_pending(client):
    from app.engine.matching import DepthSnapshot, Level
    tid = _trade(client)
    # Shallow book: 10 shares offered at 100, plus 5 at 101. Cash (500000) covers all of it easily,
    # so any unfilled part is book depth, not cash.
    shallow = DepthSnapshot(snapshot_id="shallow-1", instrument_key=KEY,
                            exchange_ts_ms=RELIANCE_1442.exchange_ts_ms,
                            receive_ts_ms=RELIANCE_1442.receive_ts_ms,
                            bids=(Level(D("99.9"), 100),),
                            asks=(Level(D("100"), 10), Level(D("101"), 5)))
    client.post(f"/snapshots/{KEY}", json=_depth_body(shallow))
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 20})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "CANCELLED" and body["filled_qty"] == 15 and body["requested_qty"] == 20
    assert body["reason"] == "UNFILLED_REMAINDER_CANCELLED"
    assert client.get(f"/orders/{body['order_id']}").json()["status"] == "CANCELLED"
    assert client.get(f"/trades/{tid}").json()["open_qty"] == 15


def test_market_buy_refused_when_feed_is_stale(client, monkeypatch):
    tid = _trade(client)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", 0)
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 1})
    assert r.status_code == 409 and "FEED_STALE" in r.json()["detail"]


def test_market_buy_with_stop_is_refused_until_it_fills(client):
    tid = _trade(client)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "MARKET", "qty": 1,
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1300"}})
    assert r.status_code == 422 and "after it fills" in r.json()["detail"]


def test_sell_edit_switches_stop_to_limit(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    stop = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"}).json()
    r = client.patch(f"/orders/{stop['order_id']}", json={"qty": 5, "kind": "LIMIT", "limit_price": "1500"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order_type"] == "LIMIT" and body["sl_kind"] is None and body["status"] == "PENDING"


def test_sell_edit_qty_beyond_free_shares_refused(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    stop = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"}).json()
    r = client.patch(f"/orders/{stop['order_id']}", json={"qty": 6, "kind": "SL", "sl_kind": "INTRADAY_HARD",
                                                          "trigger_price": "1300"})
    assert r.status_code == 409 and "exceeds free shares" in r.json()["detail"]


def test_unprotected_position_is_an_alert(client):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    alerts = client.get("/alerts").json()["unprotected_positions"]
    assert [a["trade_id"] for a in alerts] == [tid]
    client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    assert client.get("/alerts").json()["unprotected_positions"] == []


class _FixedMark:
    """Stands in for the mark book: one fresh last price for every instrument."""
    def __init__(self, price):
        self.price = price

    def get(self, key, now):
        return self.price


def test_stop_at_or_above_fresh_last_price_refused(client, monkeypatch):
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    monkeypatch.setattr(api._State, "marks", _FixedMark(D("1290")))
    refused = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    assert refused.status_code == 422 and "would fire at once" in refused.json()["detail"]
    accepted = client.post(f"/trades/{tid}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1280"})
    assert accepted.status_code == 200, accepted.text

def test_editing_a_stop_up_past_the_last_price_is_refused(client, monkeypatch):
    """Dragging an existing stop above the last price would fire it on the next tick."""
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    monkeypatch.setattr(api._State, "marks", _FixedMark(D("1290")))
    oid = client.post(f"/trades/{tid}/stops",
                      json={"kind": "INTRADAY_HARD", "stop_price": "1280"}).json()["order_id"]
    edit = {"qty": 5, "kind": "SL", "sl_kind": "INTRADAY_HARD", "trigger_price": "1300"}
    refused = client.patch(f"/orders/{oid}", json=edit)
    assert refused.status_code == 422 and "would fire at once" in refused.json()["detail"]
    below = client.patch(f"/orders/{oid}", json={**edit, "trigger_price": "1285"})
    assert below.status_code == 200, below.text


def test_stop_attached_to_a_buy_is_checked_against_the_last_price(client, monkeypatch):
    """The same rule applies when the stop travels with a buy order on a held position."""
    tid = _trade(client)
    _open_position(client, tid, qty=5)
    monkeypatch.setattr(api._State, "marks", _FixedMark(D("1290")))
    refused = client.post("/orders", json={
        "trade_id": tid, "side": "BUY", "order_type": "LIMIT", "qty": 5,
        "limit_price": "1400", "validity": "GTC",
        "stop": {"kind": "INTRADAY_HARD", "stop_price": "1300"}})
    assert refused.status_code == 422 and "would fire at once" in refused.json()["detail"]
    accepted = client.post("/orders", json={
        "trade_id": tid, "side": "BUY", "order_type": "LIMIT", "qty": 5,
        "limit_price": "1400", "validity": "GTC",
        "stop": {"kind": "INTRADAY_HARD", "stop_price": "1280"}})
    assert accepted.status_code == 200, accepted.text
