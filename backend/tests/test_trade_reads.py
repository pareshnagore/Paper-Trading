"""Protection on trade reads, and realised P&L on the portfolio readout.

The order-edit sheet needs the trade's stop (including one set before the entry fills), and the
Analytics screen needs the portfolio's realised figure.
"""

from decimal import Decimal as D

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


def test_trades_carry_entry_and_exit_prices(client):
    """The closed card shows both prices: avg_cost is None once the position has closed, so the
    list carries the quantity-weighted average of the buy fills and of the sell fills."""
    tid = _trade(client)
    _open_position(client, tid, qty=5)                   # limit buy 1400 fills at the best ask 1367.8
    params = {"portfolio_id": _pid(client, "Momentum")}
    row = [t for t in client.get("/trades", params=params).json() if t["trade_id"] == tid][0]
    assert row["entry_price"] == "1367.80" and row["exit_price"] is None
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.post(f"/trades/{tid}/exit-all").status_code == 200  # market sell at best bid 1367.7
    row = [t for t in client.get("/trades", params=params).json() if t["trade_id"] == tid][0]
    assert row["status"] == "CLOSED"
    assert row["avg_cost"] is None
    assert row["entry_price"] == "1367.80"
    assert row["exit_price"] == "1367.70"


def test_fills_for_an_instrument_cover_every_portfolio(client):
    """The chart's marks: one dot per order for the stock in any portfolio, and the trade's
    average entry and exit levels."""
    closed = _trade(client)                              # Momentum: buy 5, exit all
    _open_position(client, closed, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.post(f"/trades/{closed}/exit-all").status_code == 200
    other = client.post("/trades", json={"portfolio": "Swing", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    _open_position(client, other, qty=2)                 # Swing: still open, buy only
    body = client.get("/fills", params={"instrument_key": KEY}).json()
    assert {(f["trade_id"], f["side"], f["price"], f["qty"]) for f in body["fills"]} == {
        (closed, "BUY", "1367.80", 5), (closed, "SELL", "1367.70", 5), (other, "BUY", "1367.80", 2)}
    assert all(isinstance(f["ts_ms"], int) and f["order_id"] for f in body["fills"])
    assert {(lv["trade_id"], lv["kind"], lv["price"]) for lv in body["levels"]} == {
        (closed, "ENTRY", "1367.80"), (closed, "EXIT", "1367.70"), (other, "ENTRY", "1367.80")}
    # Each level carries the bar it anchors on: the first buy's fill time for an entry, the
    # last sell's for an exit.
    closed_fills = {f["side"]: f["ts_ms"] for f in body["fills"] if f["trade_id"] == closed}
    levels = {(lv["trade_id"], lv["kind"]): lv["ts_ms"] for lv in body["levels"]}
    assert levels[(closed, "ENTRY")] == closed_fills["BUY"]
    assert levels[(closed, "EXIT")] == closed_fills["SELL"]
    assert client.get("/fills", params={"instrument_key": "NSE_EQ|NOPE"}).json()["fills"] == []


def test_one_order_walking_depth_levels_is_one_mark_at_its_average_price(client):
    tid = _trade(client)
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 360, "limit_price": "1367.9", "validity": "GTC"})
    assert r.status_code == 200, r.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    fills = client.get("/fills", params={"instrument_key": KEY}).json()["fills"]
    assert [(f["side"], f["qty"], f["price"]) for f in fills] == [("BUY", 360, "1367.81")]
    assert len(fills) == 1                               # 307 + 53 across two levels: one row


def _pid(client, name):
    return [p for p in client.get("/portfolios").json() if p["name"] == name][0]["id"]

def test_a_cancelled_idea_is_not_open(client):
    """No fills and nothing working: the trade is an idea, not an open position."""
    tid = _trade(client)
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 10, "limit_price": "1400",
                                       "validity": "GTC"}).json()["order_id"]
    rows = client.get("/trades", params={"portfolio_id": _pid(client, "Momentum")}).json()
    assert [r for r in rows if r["trade_id"] == tid][0]["has_live_order"] is True
    assert client.post(f"/orders/{oid}/cancel").status_code == 200
    rows = client.get("/trades", params={"portfolio_id": _pid(client, "Momentum")}).json()
    row = [r for r in rows if r["trade_id"] == tid][0]
    assert row["has_live_order"] is False and row["open_qty"] == 0


def test_symbol_search_suggests_by_symbol_and_by_name(client):
    hits = client.get("/instruments/search", params={"q": "RELIA"}).json()
    assert "RELIANCE" in [h["symbol"] for h in hits]
    assert hits[0]["instrument_key"].startswith("NSE_EQ|")
    by_name = client.get("/instruments/search", params={"q": "reliance industries"}).json()
    assert any(h["symbol"] == "RELIANCE" for h in by_name)
    assert len(hits) <= 5
    assert client.get("/instruments/search", params={"q": "r"}).json() == []


def test_master_reloads_when_the_file_changes(tmp_path, monkeypatch):
    """The monthly refresh swaps the file; the add box picks it up without a service restart."""
    import gzip
    import json
    import os

    from app import api as api_mod

    master = tmp_path / "NSE.json.gz"

    def write(symbols):
        rows = [{"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": s,
                 "instrument_key": f"NSE_EQ|{s}", "name": s} for s in symbols]
        master.write_bytes(gzip.compress(json.dumps(rows).encode()))
        st = master.stat()
        os.utime(master, (st.st_atime, st.st_mtime + 5))       # a fresh mtime, as a download has
        return master

    monkeypatch.setattr(api_mod, "INSTRUMENT_MASTER", write(["AAA"]))
    monkeypatch.setattr(api_mod, "_master_cache", None)
    monkeypatch.setattr(api_mod, "_master_stamp", None)
    assert list(api_mod._master()) == ["AAA"]

    write(["BBB", "CCC"])                                       # the swap, same path
    assert sorted(api_mod._master()) == ["BBB", "CCC"]


def test_trade_for_trade_symbol_is_searchable_and_labelled(client):
    """A stock in the BE series must be findable and marked: the exchange allows delivery only.

    HFCL sat in BE, so an EQ-only master made it invisible in the add box even though the master
    has it - the owner read that as "not in the symbol master".
    """
    hit = [h for h in client.get("/instruments/search", params={"q": "HFCL"}).json()
           if h["symbol"] == "HFCL"][0]
    assert hit["instrument_key"] == "NSE_EQ|INE548A01028"      # the right row, by ISIN
    assert hit["t2t"] is True
    assert "t2t" not in client.get("/instruments/search", params={"q": "RELIANCE"}).json()[0]
    assert client.post("/watchlists/Swing/items", json={"symbol": "HFCL"}).status_code == 200
