"""Reorder watchlists, fill time on orders, and the portfolio summary."""

from decimal import Decimal

from tests.test_api import KEY, client  # noqa: F401  (fixture)


def _trade(client, portfolio="Momentum", key=KEY, symbol="RELIANCE"):
    return client.post("/trades", json={"portfolio": portfolio, "instrument_key": key,
                                        "symbol": symbol}).json()["trade_id"]


def test_reorder_watchlist_moves_symbols_and_persists(client):
    # RELIANCE and TCS are in the NSE master; add both so the reorder path always runs.
    for sym in ("RELIANCE", "TCS"):
        assert client.post("/watchlists/Momentum/items", json={"symbol": sym}).status_code == 200
    syms = [i["symbol"] for i in {w["name"]: w["items"] for w in client.get("/watchlists").json()}["Momentum"]]
    assert sorted(syms) == ["RELIANCE", "TCS"]
    rev = list(reversed(syms))
    r = client.put("/watchlists/Momentum/order", json={"symbols": rev})
    assert r.status_code == 200, r.text
    after = [i["symbol"] for i in {w["name"]: w["items"] for w in client.get("/watchlists").json()}["Momentum"]]
    assert after == rev


def test_reorder_rejects_missing_or_extra_symbols(client):
    client.post("/watchlists/Value/items", json={"symbol": "RELIANCE"})
    r = client.put("/watchlists/Value/order", json={"symbols": ["NOT_IN_LIST"]})
    assert r.status_code == 422


def test_reorder_rejects_duplicates_and_unknown_list(client):
    r = client.put("/watchlists/Value/order", json={"symbols": ["A", "A"]})
    assert r.status_code == 422
    assert client.put("/watchlists/Nope/order", json={"symbols": ["A"]}).status_code == 404


def test_orders_carry_fill_time_null_until_filled(client):
    tid = _trade(client)
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 5, "limit_price": "1000", "validity": "GTC"})
    oid = r.json()["order_id"]
    rows = client.get(f"/orders?trade_id={tid}").json()
    assert rows[0]["id"] == oid and rows[0]["filled_at_ms"] is None


def test_summary_empty_portfolio_is_zero_and_roi_null_is_not_zero(client):
    pid = next(p["id"] for p in client.get("/portfolios").json() if p["name"] == "Value")
    s = client.get(f"/portfolios/{pid}/summary").json()
    assert s["name"] == "Value"
    assert s["positions"] == 0
    assert s["used_capital"] == "0"
    assert s["initial_capital"] == s["cash"] == s["equity"]
    assert s["unvalued"] is False
    assert s["roi_pct"] == "0.00"  # no positions, no P&L: flat, not missing


def test_summary_unknown_portfolio_404(client):
    assert client.get("/portfolios/nope/summary").status_code == 404
