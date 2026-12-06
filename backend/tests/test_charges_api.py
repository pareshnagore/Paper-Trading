"""API surface for charges: the ledger route, per-trade net figures, portfolio charges."""

from decimal import Decimal

from tests.test_api import KEY, _depth_body, client  # noqa: F401  (fixtures used by name)
from tests.test_matching import RELIANCE_1442

D = Decimal


def _bought_trade(client, qty=100, limit="1400"):
    trade = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                         "symbol": "RELIANCE"}).json()["trade_id"]
    order = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                         "qty": qty, "limit_price": limit}).json()["order_id"]
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    return trade, order


def test_trade_read_carries_charges_and_net(client):
    trade, _ = _bought_trade(client)
    t = client.get(f"/trades/{trade}").json()
    assert D(t["charges"]) > 0
    assert D(t["realised_net"]) == D(t["realised_gross"]) - D(t["charges"])


def test_portfolios_carry_charges(client):
    _bought_trade(client)
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    assert D(pf["charges"]) > 0


def test_ledger_rows_tie_to_cash(client):
    trade, _ = _bought_trade(client)
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    out = client.get("/ledger", params={"portfolio_id": pf["id"]}).json()
    kinds = [r["kind"] for r in out["rows"]]
    assert kinds[0] == "CAPITAL"
    assert "BUY" in kinds and "CHARGE" in kinds
    # The last row's running balance is the portfolio's cash, and every charge is a debit.
    assert D(out["rows"][-1]["balance"]) == D(pf["cash"])
    assert D(out["cash"]) == D(pf["cash"])
    charges = [r for r in out["rows"] if r["kind"] == "CHARGE"]
    assert all(D(r["amount"]) < 0 for r in charges)
    assert sum(D(c["amount"]) for c in out["charges_by_component"]) == D(pf["charges"])
    assert {r["trade_id"] for r in charges} == {trade}


def test_ledger_limit_keeps_the_newest_rows(client):
    trade, _ = _bought_trade(client)
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    full = client.get("/ledger", params={"portfolio_id": pf["id"]}).json()
    tail = client.get("/ledger", params={"portfolio_id": pf["id"], "limit": 3}).json()
    assert len(tail["rows"]) == 3
    assert tail["rows"][-1] == full["rows"][-1]
    # The balance is computed over the whole history, so it still ties to cash.
    assert D(tail["cash"]) == D(full["cash"])


def test_ledger_unknown_portfolio_is_404(client):
    assert client.get("/ledger", params={"portfolio_id": "pf_nope"}).status_code == 404


def test_summary_is_net_of_charges(client):
    trade, _ = _bought_trade(client)
    client.post("/orders", json={"trade_id": trade, "side": "SELL", "order_type": "MARKET",
                                 "qty": 100, "validity": "GTC"})
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    summ = client.get(f"/portfolios/{pf['id']}/summary").json()
    assert D(summ["charges_total"]) > 0
    # Net is the account arithmetic: what is left, less what was put in.
    assert D(summ["total_pnl_net"]) == D(summ["equity"]) - D(summ["initial_capital"])
    assert D(summ["total_pnl_net"]) == D(summ["realised_net"])
    assert D(summ["total_pnl_gross"]) > D(summ["total_pnl_net"])
