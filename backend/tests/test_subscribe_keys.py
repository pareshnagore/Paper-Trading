"""Feed subscription must include watchlist symbols and every instrument with an active order."""

from app import api
from tests.test_api import KEY, client  # noqa: F401  (fixture)


def test_keys_include_open_order_instrument_not_in_config(client):
    other = "NSE_EQ|INE647O01011"  # ABFRL: not in config/watchlist.txt
    assert other not in api._watchlist_keys()
    tid = client.post("/trades", json={"portfolio": "Value", "instrument_key": other,
                                       "symbol": "ABFRL"}).json()["trade_id"]
    client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                 "qty": 1, "limit_price": "30", "validity": "GTC"})
    assert other in api._watchlist_keys()


def test_keys_include_watchlist_items(client):
    other = "NSE_EQ|INE053A01029"  # INDHOTEL
    client.post("/watchlists/Value/items", json={"symbol": "INDHOTEL"})
    assert other in api._watchlist_keys()


def test_cancelled_order_is_not_subscribed_as_order(client):
    other = "NSE_EQ|INE647O01011"
    tid = client.post("/trades", json={"portfolio": "Value", "instrument_key": other,
                                       "symbol": "ABFRL"}).json()["trade_id"]
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "30", "validity": "GTC"}).json()["order_id"]
    client.post(f"/orders/{oid}/cancel")
    assert other not in api._watchlist_keys()
