"""Portfolio accounting, position sizing and risk readout (spec section 8). Gross, charges excluded in v1.

- equity        = cash + market value of open positions (marked at LTP or the last close given by the caller)
- planned risk  = (entry - stop) * qty, the amount lost if the stop fills at the stop price
- open risk     = sum of planned risk over open trades that have a current stop
- sizing        = floor(risk_budget / risk_per_share), capped by free cash
- warnings      = open risk above 5% of equity; never blocks an order in v1

All money is Decimal. Nothing here places or changes an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from app.engine import charges as charge_engine
from app.store import charges as charge_store
from app.store import ledger
from app.store import sell_legs

RISK_PCT = Decimal("0.01")          # 1% of equity per trade (default, per portfolio config)
OPEN_RISK_WARN = Decimal("0.05")    # 5% of equity aggregate open-risk warning threshold
D0 = Decimal("0")
CENT = Decimal("0.01")              # rounding unit for money and percentages reported to the app


@dataclass(frozen=True)
class TradeRisk:
    trade_id: str
    qty: int
    avg_cost: Decimal | None
    stop: Decimal | None
    planned_risk: Decimal | None    # None when there is no stop


def size_position(equity: Decimal, entry: Decimal, stop: Decimal, free_cash: Decimal,
                  risk_pct: Decimal = RISK_PCT, tick: Decimal = Decimal("0.05")) -> int:
    """Suggested quantity for a long trade. Zero if the stop is not below entry."""
    if stop >= entry or entry <= D0 or stop <= D0:
        return 0
    risk_per_share = entry - stop
    budget = equity * risk_pct
    by_risk = int((budget / risk_per_share).to_integral_value(rounding=ROUND_FLOOR))
    by_cash = int((free_cash / entry).to_integral_value(rounding=ROUND_FLOOR))
    qty = min(by_risk, by_cash)
    return max(qty, 0)


def _current_stop(conn, trade_id: str) -> tuple[str, Decimal | None] | None:
    """The trade's protection: the active stop-loss sell, or the pending stop before the fill.

    The trigger can be None: a trailing stop requested before the entry fills has no price until
    the arming fill supplies one (see sell_legs.validate). Every caller must read that as "a stop
    exists but its risk is not a price yet", never as a number.
    """
    cur = sell_legs.current_stop(conn, trade_id)
    if cur is None:
        return None
    trig = cur["trigger_price"]
    return (cur["sl_kind"], None if trig is None else Decimal(trig))


def trade_risk(conn, trade_id: str) -> TradeRisk:
    qty, avg = ledger.position(conn, trade_id)
    cur = _current_stop(conn, trade_id)
    stop = cur[1] if cur else None
    planned = None
    if qty > 0 and avg is not None and stop is not None:
        planned = (avg - stop) * qty
        if planned < D0:
            planned = D0  # a stop above cost is a locked gain, not a risk
    return TradeRisk(trade_id, qty, avg, stop, planned)


def positions_used(conn, portfolio_id: str) -> int:
    """Slots in use: a trade holding shares, or one with a working buy and no fill yet.

    A trade that was created and abandoned (no fills, no working order) does not count, and a
    fully exited trade frees its slot. Buying more of an existing trade never adds a slot.
    """
    return conn.execute(
        "SELECT COUNT(*) FROM trades t WHERE t.portfolio_id = ? AND ("
        " (SELECT COALESCE(SUM(CASE WHEN e.side='BUY' THEN e.qty ELSE -e.qty END), 0) "
        "  FROM executions e WHERE e.trade_id = t.id) > 0"
        " OR EXISTS (SELECT 1 FROM orders o WHERE o.trade_id = t.id AND o.side = 'BUY' "
        "            AND o.status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED')))",
        (portfolio_id,)).fetchone()[0]


def portfolio_readout(conn, portfolio_id: str, marks: dict[str, Decimal]) -> dict:
    """Portfolio view. marks maps instrument_key -> price used to value open positions.

    A position with no mark is reported as UNVALUED and excluded from equity (never
    valued at cost or a substitute price).
    """
    cash = ledger.portfolio_cash(conn, portfolio_id)
    reserved = ledger.reserved_cash(conn, portfolio_id)
    initial = Decimal(conn.execute("SELECT initial_capital FROM portfolios WHERE id = ?",
                                   (portfolio_id,)).fetchone()[0])
    # Positions come from executions, not the status flag. realized_gross is the cached per-trade
    # figure (partial exits included); it is text, so the sum is done here in Decimal.
    trades = conn.execute(
        "SELECT t.id, t.instrument_key, COALESCE(i.symbol, t.instrument_key), t.realized_gross "
        "FROM trades t LEFT JOIN instruments i ON i.instrument_key = t.instrument_key "
        "WHERE t.portfolio_id = ?", (portfolio_id,)).fetchall()
    charges_by_trade = charge_store.by_trade(conn, portfolio_id)
    charges_total = charge_store.total(conn, portfolio_id)
    market_value = D0
    cost_basis = D0
    open_risk = D0
    realised = D0
    realised_net = D0
    charges_open = D0
    charges_pending = D0
    unvalued = []
    # Running gross P&L needs a mark and a cost for every open position. One missing and the
    # portfolio total is None, never a partial sum that reads as complete.
    cost_missing = False
    positions = []
    for tid, key, symbol, gross in trades:
        tchg = charges_by_trade.get(tid, D0)
        if gross is not None:
            realised += Decimal(gross)
        r = trade_risk(conn, tid)
        if r.qty == 0:
            if gross is not None:
                realised_net += Decimal(gross) - tchg
            continue
        charges_open += tchg
        # STT and stamp duty on these shares are only charged when they are sold, so report what
        # the exit will still cost instead of leaving it implied.
        charges_pending += charge_engine.pending_for_open_trade(charge_store.executions(conn, tid))
        mark = marks.get(key)
        pnl_gross = None
        pnl_pct = None
        if r.avg_cost is None:
            cost_missing = True
        else:
            cost = r.avg_cost * r.qty
            cost_basis += cost
            if mark is not None:
                # Gross running P&L on the shares still held: no charges, no realised part.
                pnl_gross = (mark - r.avg_cost) * r.qty
                if cost > D0:
                    pnl_pct = (pnl_gross / cost) * 100
        if mark is None:
            unvalued.append(tid)
        else:
            market_value += mark * r.qty
        if r.planned_risk is not None:
            open_risk += r.planned_risk
        positions.append({"trade_id": tid, "instrument_key": key, "symbol": symbol, "qty": r.qty,
                          "avg_cost": None if r.avg_cost is None else str(r.avg_cost),
                          "stop": None if r.stop is None else str(r.stop),
                          "planned_risk": None if r.planned_risk is None else str(r.planned_risk),
                          "mark": None if mark is None else str(mark),
                          "pnl_gross": None if pnl_gross is None else
                          str(pnl_gross.quantize(CENT, rounding=ROUND_HALF_UP)),
                          "pnl_pct": None if pnl_pct is None else
                          str(pnl_pct.quantize(CENT, rounding=ROUND_HALF_UP))})
    equity = cash + market_value
    warn = equity > D0 and open_risk > equity * OPEN_RISK_WARN
    cap_row = conn.execute("SELECT max_positions FROM portfolios WHERE id = ?",
                           (portfolio_id,)).fetchone()
    return {
        "portfolio_id": portfolio_id,
        "cash": str(cash),
        "reserved_cash": str(reserved),
        "free_cash": str(cash - reserved),
        "market_value": str(market_value),
        "equity": str(equity),
        "open_risk": str(open_risk),
        # The sizing rule itself, so the app can show "1% cap" without repeating the constant.
        "risk_pct_per_trade": str(RISK_PCT),
        "open_risk_pct": None if equity <= D0 else str((open_risk / equity).quantize(Decimal("0.0001"))),
        "realised_gross": str(realised.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "realised_net": str(realised_net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        # Gross running P&L on the open positions: marked value less what they cost. None when a
        # position has no mark or no average cost, matching unvalued_trades.
        "cost_basis": str(cost_basis.quantize(CENT, rounding=ROUND_HALF_UP)),
        "unrealised_gross": None if (unvalued or cost_missing) else
        str((market_value - cost_basis).quantize(CENT, rounding=ROUND_HALF_UP)),
        "charges_total": str(charges_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "charges_open": str(charges_open.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "charges_pending": str(charges_pending.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "return_pct": None if initial <= D0 else str(((realised_net / initial) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "slots_used": positions_used(conn, portfolio_id),
        "slots_limit": None if cap_row is None else cap_row[0],
        "open_risk_warning": warn,
        "unvalued_trades": unvalued,
        "positions": positions,
        "basis": "net of Upstox charges (brokerage, STT, exchange, SEBI, stamp, DP, GST)",
    }
