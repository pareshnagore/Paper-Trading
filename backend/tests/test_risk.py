"""Step 6: sizing, planned risk, portfolio readout, ring-fencing, warnings."""

from decimal import Decimal as D

import pytest

from app.engine import risk as rk
from app.engine import stops as sp
from app.engine.matching import OrderType, Side
from app.store import sell_legs as ss
from app.store import store as st

KEY = "NSE_EQ|INE002A01018"


@pytest.fixture()
def conn(tmp_path):
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


def _fill(conn, tid, qty, price, side="BUY"):
    oid = st.place_order(conn, tid, Side.BUY if side == "BUY" else Side.SELL,
                         OrderType.LIMIT, qty, D(price)) if side == "BUY" else None
    if side == "BUY":
        with st._tx(conn):
            conn.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                         " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                         " VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (oid, tid, "BUY", price, qty, f"s{oid}", 0, 1, 1, 1))
        conn.execute("UPDATE trades SET status='OPEN' WHERE id=?", (tid,))


def _pf(conn, name="Momentum", cap="500000"):
    return st.create_portfolio(conn, name, D(cap))


# ---- sizing ----

def test_size_is_one_percent_risk_over_risk_per_share():
    # equity 5,00,000 -> budget 5,000; entry 1400 stop 1380 -> risk/share 20 -> 250 shares
    assert rk.size_position(D("500000"), D("1400"), D("1380"), D("500000")) == 250


def test_size_capped_by_free_cash():
    # risk allows 250 but only 1,40,000 cash -> 100 shares
    assert rk.size_position(D("500000"), D("1400"), D("1380"), D("140000")) == 100


def test_size_zero_when_stop_not_below_entry():
    assert rk.size_position(D("500000"), D("1400"), D("1400"), D("500000")) == 0
    assert rk.size_position(D("500000"), D("1400"), D("1450"), D("500000")) == 0


def test_size_floors_not_rounds():
    # budget 5000 / risk 30 = 166.67 -> 166
    assert rk.size_position(D("500000"), D("1400"), D("1370"), D("500000")) == 166


# ---- planned risk ----

def test_planned_risk_is_entry_minus_stop_times_qty(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    ss.set_stop(conn, tid, sp.DAILY, D("1380"))
    r = rk.trade_risk(conn, tid)
    assert r.planned_risk == D("200.00")


def test_stop_above_cost_is_locked_gain_not_risk(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    ss.set_stop(conn, tid, sp.DAILY, D("1380"))      # initial stop below cost: allowed
    ss.set_stop(conn, tid, sp.DAILY, D("1420"))      # moved above cost later: allowed (locks a gain)
    assert rk.trade_risk(conn, tid).planned_risk == D("0")


def test_initial_stop_above_cost_is_refused(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    with pytest.raises(sp.StopError):
        ss.set_stop(conn, tid, sp.DAILY, D("1420"))


def test_no_stop_means_no_planned_risk(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    assert rk.trade_risk(conn, tid).planned_risk is None


def test_planned_risk_uses_current_stop_version(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    ss.set_stop(conn, tid, sp.DAILY, D("1380"))
    ss.set_stop(conn, tid, sp.DAILY, D("1390"))
    assert rk.trade_risk(conn, tid).planned_risk == D("100.00")


# ---- portfolio readout ----

def test_readout_equity_and_open_risk(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")          # cash 500000 - 14000 = 486000
    ss.set_stop(conn, tid, sp.DAILY, D("1380"))
    out = rk.portfolio_readout(conn, pid, {KEY: D("1410")})
    assert D(out["cash"]) == D("486000")
    assert D(out["market_value"]) == D("14100")
    assert D(out["equity"]) == D("500100")
    assert D(out["open_risk"]) == D("200")
    assert out["open_risk_warning"] is False


def test_unmarked_position_is_unvalued_not_at_cost(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 10, "1400.00")
    out = rk.portfolio_readout(conn, pid, {})
    assert out["unvalued_trades"] == [tid]
    assert D(out["market_value"]) == D("0")


def test_open_risk_warning_above_five_percent(conn):
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 100, "1400.00")
    ss.set_stop(conn, tid, sp.DAILY, D("1300"))   # risk 10,000 = 2% of 5,00,000: no warning
    assert rk.portfolio_readout(conn, pid, {KEY: D("1400")})["open_risk_warning"] is False
    ss.set_stop(conn, tid, sp.DAILY, D("1200"))   # risk 20,000 = 4%: still no warning
    assert rk.portfolio_readout(conn, pid, {KEY: D("1400")})["open_risk_warning"] is False
    ss.set_stop(conn, tid, sp.DAILY, D("1100"))   # risk 30,000 = 6%: warning
    assert rk.portfolio_readout(conn, pid, {KEY: D("1400")})["open_risk_warning"] is True


def test_warning_never_blocks_an_order(conn):
    # v1 rule: a breach is reported, not enforced. Placing another order still works.
    from app.store import ledger
    pid = _pf(conn)
    tid = st.create_trade(conn, pid, KEY)
    _fill(conn, tid, 100, "1400.00")
    ss.set_stop(conn, tid, sp.DAILY, D("1100"))
    ledger.check_can_place(conn, tid, Side.BUY, OrderType.LIMIT, 1, D("1000"))  # must not raise


def test_portfolios_are_ring_fenced_in_readout(conn):
    a = _pf(conn, "Momentum")
    b = _pf(conn, "Value")
    ta = st.create_trade(conn, a, KEY)
    _fill(conn, ta, 10, "1400.00")
    out_b = rk.portfolio_readout(conn, b, {KEY: D("1400")})
    assert D(out_b["cash"]) == D("500000")
    assert out_b["positions"] == []
    assert D(rk.portfolio_readout(conn, a, {KEY: D("1400")})["cash"]) == D("486000")


def test_readout_basis_is_stated_as_net(conn):
    pid = _pf(conn)
    basis = rk.portfolio_readout(conn, pid, {})["basis"]
    assert "net" in basis and "charge" in basis
