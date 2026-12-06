"""Ledger rules on top of the store: cash, position, reservations, sell guard.

Uses the real RELIANCE depth snapshot from test_matching.
"""

from decimal import Decimal

import pytest

from app.engine.matching import OrderType, Side
from app.store import ledger as L
from app.store import store as st
from tests.test_matching import RELIANCE_1442

D = Decimal
KEY = "NSE_EQ|INE002A01018"


@pytest.fixture()
def conn(tmp_path):
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


@pytest.fixture()
def pf(conn):
    return st.create_portfolio(conn, "Momentum", D("500000"))


@pytest.fixture()
def trade(conn, pf):
    return st.create_trade(conn, pf, KEY)


def _best_ask():
    return RELIANCE_1442.asks[0].price


def test_cash_starts_at_capital(conn, pf):
    assert L.portfolio_cash(conn, pf) == D("500000")


def test_buy_fill_reduces_cash_by_notional(conn, pf, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    fills = conn.execute("SELECT price, qty FROM executions WHERE order_id=? AND side='BUY'", (oid,)).fetchall()
    notional = sum(D(p) * q for p, q in fills)
    charged = sum(D(a) for (a,) in conn.execute("SELECT amount FROM charges WHERE portfolio_id=?", (pf,)))
    assert charged > 0
    assert L.portfolio_cash(conn, pf) == D("500000") - notional - charged


def test_position_and_average_cost_after_buy(conn, trade):
    oid = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    qty, avg = L.position(conn, trade)
    assert qty == 100
    assert avg == RELIANCE_1442.asks[0].price  # 100 fits in the best ask level


def test_sell_reduces_position_and_restores_cash(conn, pf, trade):
    b = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, b, RELIANCE_1442)
    cash_after_buy = L.portfolio_cash(conn, pf)
    charged_before = sum(D(a) for (a,) in conn.execute(
        "SELECT amount FROM charges WHERE portfolio_id=?", (pf,)))
    # sell 100 into the bids
    L.check_can_place(conn, trade, Side.SELL, OrderType.MARKET, 100, None)
    s = st.place_order(conn, trade, Side.SELL, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, s, RELIANCE_1442)
    assert L.position(conn, trade)[0] == 0
    # Round trip at 100 qty: cash moves by bid notional minus ask notional, i.e. the spread paid.
    buy_fills = conn.execute("SELECT price, qty FROM executions WHERE order_id=? AND side='BUY'", (b,)).fetchall()
    sell_fills = conn.execute("SELECT price, qty FROM executions WHERE order_id=? AND side='SELL'", (s,)).fetchall()
    # The sell leg carries its own charges plus the buy-side STT and stamp the exit settles.
    charged_now = sum(D(a) for (a,) in conn.execute(
        "SELECT amount FROM charges WHERE portfolio_id=?", (pf,))) - charged_before
    assert charged_now > 0
    expected = cash_after_buy + sum(D(p) * q for p, q in sell_fills) - charged_now
    assert L.portfolio_cash(conn, pf) == expected
    assert sum(D(p) * q for p, q in sell_fills) < sum(D(p) * q for p, q in buy_fills)


def test_buy_refused_when_cash_insufficient(conn, pf, trade):
    with pytest.raises(L.LedgerError, match="insufficient free cash"):
        L.check_can_place(conn, trade, Side.BUY, OrderType.LIMIT, 1000, D("2000"))


def test_market_buy_needs_reference_ask(conn, trade):
    with pytest.raises(L.LedgerError, match="reference ask"):
        L.check_can_place(conn, trade, Side.BUY, OrderType.MARKET, 10, None)


def test_pending_limit_buy_reserves_cash(conn, pf, trade):
    # 500000 free; a pending buy of 300 @ 1000 reserves 300000
    st.place_order(conn, trade, Side.BUY, OrderType.LIMIT, 300, D("1000"))
    with pytest.raises(L.LedgerError, match="insufficient free cash"):
        L.check_can_place(conn, trade, Side.BUY, OrderType.LIMIT, 300, D("1000"))  # 300000 more than free 200000


def test_sell_refused_beyond_position(conn, trade):
    with pytest.raises(L.LedgerError, match="exceeds free position"):
        L.check_can_place(conn, trade, Side.SELL, OrderType.LIMIT, 10, D("1400"))


def test_pending_sell_reserves_quantity(conn, trade):
    b = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, b, RELIANCE_1442)
    st.place_order(conn, trade, Side.SELL, OrderType.LIMIT, 60, D("1000"))  # rests, reserves 60
    with pytest.raises(L.LedgerError, match="exceeds free position"):
        L.check_can_place(conn, trade, Side.SELL, OrderType.LIMIT, 50, D("1000"))  # only 40 free


def test_portfolios_are_ring_fenced(conn, pf, trade):
    other = st.create_portfolio(conn, "Value", D("500000"))
    other_trade = st.create_trade(conn, other, KEY)
    b = st.place_order(conn, trade, Side.BUY, OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, b, RELIANCE_1442)
    assert L.portfolio_cash(conn, other) == D("500000")
    assert L.position(conn, other_trade) == (0, None)


def test_checked_order_refused_stores_nothing(conn, trade):
    before = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    with pytest.raises(L.LedgerError):
        st.place_checked_order(conn, trade, Side.SELL, OrderType.LIMIT, 10, D("1400"))
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before


def test_checked_order_accepted_stores_order(conn, trade):
    oid = st.place_checked_order(conn, trade, Side.BUY, OrderType.LIMIT, 10, D("1000"))
    row = conn.execute("SELECT status FROM orders WHERE id=?", (oid,)).fetchone()
    assert row[0] == "PENDING"
