"""Charges: the rate arithmetic, the delivery/intraday split, and the effect on cash.

The expected figures are the Upstox table for a Rs 1,00,000 buy and a Rs 1,00,000 sell:

    delivery   brokerage 40.00  STT 200.00  exchange 6.90  SEBI 0.20  GST 8.48
               stamp 15.00  DP 15.93                                        total 286.51
    intraday   brokerage 40.00  STT  25.00  exchange 6.90  SEBI 0.20  GST 8.48
               stamp  3.00                                                   total  83.58
"""

import datetime as dt
from decimal import Decimal

import pytest

from app.engine import charges as ce
from app.engine import risk as risk_engine
from app.feed import market_hours as mh
from app.store import charges as charge_store
from app.store import store as st
from tests.conftest import KEY

D = Decimal


def ms(day: str, hour: int) -> int:
    """Epoch ms for an IST wall-clock instant, e.g. ms('2026-12-01', 10)."""
    y, m, d = (int(x) for x in day.split("-"))
    return int(dt.datetime(y, m, d, hour, 0, tzinfo=mh.IST).timestamp() * 1000)


ORDER_BUY, ORDER_SELL = "or_buy", "or_sell"


def _exec(eid, order_id, side, price, qty, ts):
    return {"id": eid, "order_id": order_id, "side": side, "price": str(price),
            "qty": qty, "created_at_ms": ts}


def _sum(rows, kind):
    return sum((r["amount"] for r in rows if r["kind"] == kind), D("0"))


def test_delivery_round_trip_matches_the_upstox_table():
    # 400 shares at 250 = Rs 1,00,000 bought on day 1, sold on day 2.
    rows = ce.compute([_exec(1, ORDER_BUY, "BUY", "250", 400, ms("2026-12-01", 10)),
                       _exec(2, ORDER_SELL, "SELL", "250", 400, ms("2026-12-02", 10))], KEY)
    assert _sum(rows, ce.BROKERAGE) == D("40.00")
    assert _sum(rows, ce.STT_BUY) == D("100.00")
    assert _sum(rows, ce.STT_SELL) == D("100.00")
    assert _sum(rows, ce.EXCHANGE) == D("6.90")
    assert _sum(rows, ce.SEBI) == D("0.20")
    assert _sum(rows, ce.GST) == D("8.48")
    assert _sum(rows, ce.STAMP_BUY) == D("15.00")
    assert _sum(rows, ce.DP) == D("15.93")
    assert sum((r["amount"] for r in rows), D("0")) == D("286.51")


def test_intraday_round_trip_matches_the_upstox_table():
    # Same day: STT on the sell only, cheaper stamp, no DP.
    rows = ce.compute([_exec(1, ORDER_BUY, "BUY", "250", 400, ms("2026-12-01", 10)),
                       _exec(2, ORDER_SELL, "SELL", "250", 400, ms("2026-12-01", 14))], KEY)
    assert _sum(rows, ce.BROKERAGE) == D("40.00")
    assert _sum(rows, ce.STT_SELL) == D("25.00")
    assert _sum(rows, ce.STT_BUY) == D("0")
    assert _sum(rows, ce.STAMP_BUY) == D("3.00")
    assert _sum(rows, ce.DP) == D("0")
    assert sum((r["amount"] for r in rows), D("0")) == D("83.58")


def test_mixed_sell_splits_intraday_and_delivery_shares_fifo():
    # 60 bought yesterday, 40 bought today, 100 sold today: 40 intraday, 60 delivery.
    rows = ce.compute([_exec(1, "o1", "BUY", "100", 60, ms("2026-12-01", 10)),
                       _exec(2, "o2", "BUY", "100", 40, ms("2026-12-02", 10)),
                       _exec(3, "o3", "SELL", "100", 100, ms("2026-12-02", 14))], KEY)
    # sell STT = 40 x 100 x 0.025% + 60 x 100 x 0.1%
    assert _sum(rows, ce.STT_SELL) == D("7.00")
    # buy STT only on the 60 delivery shares
    assert _sum(rows, ce.STT_BUY) == D("6.00")
    # stamp = 40 x 100 x 0.003% + 60 x 100 x 0.015%
    assert _sum(rows, ce.STAMP_BUY) == D("1.02")
    assert _sum(rows, ce.DP) == D("15.93")


def test_brokerage_is_per_order_not_per_fill():
    rows = ce.compute([_exec(1, "o1", "BUY", "100", 10, ms("2026-12-01", 10)),
                       _exec(2, "o1", "BUY", "100", 10, ms("2026-12-01", 10)),
                       _exec(3, "o1", "BUY", "100", 10, ms("2026-12-01", 10))], KEY)
    assert _sum(rows, ce.BROKERAGE) == D("20.00")
    assert len([r for r in rows if r["kind"] == ce.BROKERAGE]) == 1


def test_gst_is_charged_once_per_order_on_brokerage():
    # Two fills of one order: brokerage once, so GST on brokerage once, GST on turnover twice.
    rows = ce.compute([_exec(1, "o1", "BUY", "1000", 10, ms("2026-12-01", 10)),
                       _exec(2, "o1", "BUY", "1000", 10, ms("2026-12-01", 10))], KEY)
    gst = [r["amount"] for r in rows if r["kind"] == ce.GST]
    # fill 1: 18% of (20 brokerage + 0.345 exchange + 0.01 SEBI); fill 2: no brokerage
    assert gst == [D("3.66"), D("0.06")]
    assert _sum(rows, ce.GST) == D("3.72")


def test_dp_is_charged_once_per_scrip_per_day():
    rows = ce.compute([_exec(1, "o1", "BUY", "100", 100, ms("2026-12-01", 10)),
                       _exec(2, "o2", "SELL", "100", 50, ms("2026-12-02", 10)),
                       _exec(3, "o3", "SELL", "100", 50, ms("2026-12-02", 14))], KEY)
    assert _sum(rows, ce.DP) == D("15.93")
    # a sell on a later day is its own DP charge
    rows2 = ce.compute([_exec(1, "o1", "BUY", "100", 100, ms("2026-12-01", 10)),
                        _exec(2, "o2", "SELL", "100", 50, ms("2026-12-02", 10)),
                        _exec(3, "o3", "SELL", "100", 50, ms("2026-12-03", 10))], KEY)
    assert _sum(rows2, ce.DP) == D("31.86")


def test_components_round_half_up():
    # turnover chosen so exchange = 0.00345% x 1450 = 0.050025 -> 0.05
    rows = ce.compute([_exec(1, "o1", "BUY", "1", 1450, ms("2026-12-01", 10))], KEY)
    assert _sum(rows, ce.EXCHANGE) == D("0.05")
    assert all(r["amount"] == r["amount"].quantize(D("0.01")) for r in rows)


# ---------- store: charges on the fill path, cash and readouts ----------


@pytest.fixture()
def trade(conn):
    pid = st.create_portfolio(conn, "Momentum", D("500000"))
    return st.create_trade(conn, pid, KEY, setup="Breakout", thesis="test")


def _fill(conn, trade, order_id, side, price, qty, ts):
    """Write a filled order and its execution directly, with a chosen timestamp."""
    conn.execute(
        "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity, status,"
        " filled_qty, created_at_ms, updated_at_ms) VALUES (?,?,?, 'MARKET', ?, NULL, 'GTC',"
        " 'FILLED', ?, ?, ?)", (order_id, trade, side, qty, qty, ts, ts))
    conn.execute(
        "INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
        " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?,?,?,?,?,0,?,?,?)",
        (order_id, trade, side, str(price), qty, f"snap_{order_id}", ts, ts, ts))


def test_store_charges_the_fill_and_cash_is_net(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    assert charge_store.record_for_trade(conn, trade) == 4       # brokerage, exchange, SEBI, GST
    _fill(conn, trade, "or_s", "SELL", "250", 400, ms("2026-12-02", 10))
    charge_store.record_for_trade(conn, trade)
    st.sync_trade(conn, trade)
    assert charge_store.trade_charges(conn, trade) == D("286.51")
    pid = conn.execute("SELECT portfolio_id FROM trades WHERE id=?", (trade,)).fetchone()[0]
    from app.store import ledger
    assert ledger.portfolio_cash(conn, pid) == D("499713.49")


def test_record_for_trade_is_idempotent(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    _fill(conn, trade, "or_s", "SELL", "250", 400, ms("2026-12-02", 10))
    first = charge_store.record_for_trade(conn, trade)
    assert first == 12
    assert charge_store.record_for_trade(conn, trade) == 0
    assert charge_store.trade_charges(conn, trade) == D("286.51")


def test_dp_is_shared_across_trades_of_the_same_scrip_and_day(conn, trade):
    pid = conn.execute("SELECT portfolio_id FROM trades WHERE id=?", (trade,)).fetchone()[0]
    other = st.create_trade(conn, pid, KEY, setup="x", thesis="y")
    for tid in (trade, other):
        _fill(conn, tid, f"b_{tid}", "BUY", "100", 50, ms("2026-12-01", 10))
        _fill(conn, tid, f"s_{tid}", "SELL", "100", 50, ms("2026-12-02", 10))
        charge_store.record_for_trade(conn, tid)
    dp = conn.execute("SELECT COUNT(*) FROM charges WHERE kind = 'DP'").fetchone()[0]
    assert dp == 1


def test_backfill_charges_trades_that_filled_before_the_feature(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    _fill(conn, trade, "or_s", "SELL", "250", 400, ms("2026-12-02", 10))
    conn.execute("DELETE FROM schema_meta WHERE key = 'charges_backfilled_v1'")
    assert conn.execute("SELECT COUNT(*) FROM charges").fetchone()[0] == 0
    written = charge_store.backfill(conn)
    assert written == 12
    assert charge_store.trade_charges(conn, trade) == D("286.51")
    assert charge_store.backfill(conn) == 0        # flagged: never runs twice


def test_readout_reports_net_and_pending(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    charge_store.record_for_trade(conn, trade)
    pid = conn.execute("SELECT portfolio_id FROM trades WHERE id=?", (trade,)).fetchone()[0]
    out = risk_engine.portfolio_readout(conn, pid, {KEY: D("250")})
    assert D(out["charges_total"]) == D("27.79")  # brokerage 20 + exchange 3.45 + SEBI 0.10 + GST 4.24
    # STT 0.1% + stamp 0.015% of the 1,00,000 bought, charged when the shares are sold
    assert D(out["charges_pending"]) == D("115.00")
    assert D(out["realised_net"]) == D("0")             # nothing sold yet


def test_readout_realised_net_is_gross_minus_charges(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    _fill(conn, trade, "or_s", "SELL", "260", 400, ms("2026-12-02", 10))
    charge_store.record_for_trade(conn, trade)
    st.sync_trade(conn, trade)
    pid = conn.execute("SELECT portfolio_id FROM trades WHERE id=?", (trade,)).fetchone()[0]
    out = risk_engine.portfolio_readout(conn, pid, {})
    gross = D(out["realised_gross"])
    assert gross == D("4000.00")                        # (260 - 250) x 400
    assert D(out["realised_net"]) == gross - D(out["charges_total"])
    assert D(out["return_pct"]) == (D(out["realised_net"]) / D("500000") * 100).quantize(D("0.01"))

def test_dp_line_names_the_symbol(conn, trade):
    """The DP line is read by a person: the symbol, not NSE_EQ|INE..."""
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    _fill(conn, trade, "or_s", "SELL", "250", 400, ms("2026-12-02", 10))
    charge_store.record_for_trade(conn, trade)
    basis = conn.execute("SELECT basis FROM charges WHERE kind = 'DP'").fetchone()[0]
    assert basis == "depository, RELIANCE 2026-12-02"


def test_legacy_dp_lines_are_rewritten_once(conn, trade):
    _fill(conn, trade, "or_b", "BUY", "250", 400, ms("2026-12-01", 10))
    _fill(conn, trade, "or_s", "SELL", "250", 400, ms("2026-12-02", 10))
    charge_store.record_for_trade(conn, trade)
    # exactly what an older build stored
    conn.execute("UPDATE charges SET basis = 'depository, ' || instrument_key || ' ' || day"
                 " WHERE kind = 'DP'")
    conn.execute("DELETE FROM schema_meta WHERE key = 'dp_basis_symbol'")
    st._migrate_dp_basis(conn)
    assert conn.execute("SELECT basis FROM charges WHERE kind = 'DP'").fetchone()[0] \
        == "depository, RELIANCE 2026-12-02"
    assert conn.execute("SELECT 1 FROM schema_meta WHERE key = 'dp_basis_symbol'").fetchone()
