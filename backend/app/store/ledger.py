"""Portfolio cash and position ledger for the paper store.

Long-only cash equities (spec section 2). Charges are excluded in v1; every figure is gross.

Cash and positions are derived from executions, never edited directly:
- cash     = initial_capital - sum(buy notional) + sum(sell notional)
- position = sum(buy qty) - sum(sell qty), avg cost = buy notional / buy qty (FIFO not needed
             for long-only average-cost accounting).

Reservations: an active BUY order reserves cash at its limit price (MARKET: not reservable,
so it is refused if it could not be covered at the best ask); an active SELL reserves quantity.
Reservations stop two open orders spending the same money or shares.
"""

from __future__ import annotations

from decimal import Decimal

from app.engine.matching import OrderType, Side

D0 = Decimal("0")


class LedgerError(ValueError):
    pass


def portfolio_cash(conn, portfolio_id: str) -> Decimal:
    row = conn.execute("SELECT initial_capital FROM portfolios WHERE id = ?", (portfolio_id,)).fetchone()
    if row is None:
        raise LedgerError(f"unknown portfolio {portfolio_id}")
    cash = Decimal(row[0])
    for side, price, qty in conn.execute(
        "SELECT e.side, e.price, e.qty FROM executions e "
        "JOIN trades t ON t.id = e.trade_id WHERE t.portfolio_id = ?", (portfolio_id,)):
        notional = Decimal(price) * qty
        cash += -notional if side == Side.BUY.value else notional
    # Charges are events too: cash is what is left after the broker took its cut.
    for (amount,) in conn.execute("SELECT amount FROM charges WHERE portfolio_id = ?",
                                  (portfolio_id,)):
        cash -= Decimal(amount)
    return cash


def _replay(rows) -> tuple[int, Decimal | None, Decimal, int | None]:
    """Moving-average replay over one trade's executions, in order. The only implementation."""
    pos, avg, realised, closed_at = 0, D0, D0, None
    for side, price, qty, ts in rows:
        p = Decimal(price)
        if side == Side.BUY.value:
            avg = (avg * pos + p * qty) / (pos + qty)
            pos += qty
            closed_at = None
        else:
            realised += (p - avg) * qty
            pos -= qty
            if pos == 0:
                closed_at = ts
    if pos <= 0:
        return 0, None, realised, closed_at
    return pos, avg.quantize(Decimal("0.0001")), realised, None


def trade_book(conn, trade_id: str) -> tuple[int, Decimal | None, Decimal, int | None]:
    """Replay a trade's executions in order with the moving-average cost method.

    Returns (open_qty, avg_cost, realised_gross, closed_at_ms):
    - a buy raises the average cost of the shares held;
    - a sell realises (sell price - average cost) x qty and keeps the average unchanged;
    - closed_at_ms is the sell that took the position to zero, None while any shares are held.
    Single source for position, P&L and trade status (store.sync_trade).
    """
    return _replay(conn.execute(
        "SELECT side, price, qty, created_at_ms FROM executions WHERE trade_id = ? ORDER BY id",
        (trade_id,)))


def books_for(conn, trade_ids: list[str]) -> dict[str, tuple]:
    """The same books for many trades, in one query instead of one per trade."""
    if not trade_ids:
        return {}
    ids = list(dict.fromkeys(trade_ids))
    marks = ",".join("?" * len(ids))
    rows: dict[str, list] = {tid: [] for tid in ids}
    for tid, side, price, qty, ts in conn.execute(
            f"SELECT trade_id, side, price, qty, created_at_ms FROM executions "
            f"WHERE trade_id IN ({marks}) ORDER BY id", tuple(ids)):
        rows[tid].append((side, price, qty, ts))
    return {tid: _replay(rs) for tid, rs in rows.items()}


def position(conn, trade_id: str) -> tuple[int, Decimal | None]:
    """Return (open_qty, avg_cost) for a trade, from executions (moving-average cost)."""
    open_q, avg, _, _ = trade_book(conn, trade_id)
    return open_q, avg


def reserved_cash(conn, portfolio_id: str, exclude_order: str | None = None) -> Decimal:
    rows = conn.execute(
        "SELECT o.id, o.qty, o.filled_qty, o.limit_price FROM orders o "
        "JOIN trades t ON t.id = o.trade_id "
        "WHERE t.portfolio_id = ? AND o.side = 'BUY' AND o.order_type = 'LIMIT' "
        "AND o.status IN ('PENDING','PARTIALLY_FILLED')", (portfolio_id,)).fetchall()
    total = D0
    for oid, qty, filled, lim in rows:
        if oid == exclude_order:
            continue
        total += Decimal(lim) * (qty - filled)
    return total


def reserved_qty(conn, trade_id: str, exclude_order: str | None = None) -> int:
    """Shares reserved by active sells: resting limits, market sells in progress, and waiting stops."""
    rows = conn.execute(
        "SELECT id, qty, filled_qty FROM orders WHERE trade_id = ? AND side = 'SELL' "
        "AND status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED')", (trade_id,)).fetchall()
    return sum(q - f for oid, q, f in rows if oid != exclude_order)


def check_market_buy(conn, trade_id: str, cost: Decimal) -> None:
    """A market buy executes at once: cash must cover the cost of the fills its book gives."""
    row = conn.execute("SELECT portfolio_id FROM trades WHERE id = ?", (trade_id,)).fetchone()
    if row is None:
        raise LedgerError(f"unknown trade {trade_id}")
    pid = row[0]
    free = portfolio_cash(conn, pid) - reserved_cash(conn, pid)
    if cost > free:
        raise LedgerError(f"insufficient free cash: fills cost {cost}, free {free}")


def check_can_place(conn, trade_id: str, side: Side, order_type: OrderType, qty: int,
                    limit_price: Decimal | None, best_ask: Decimal | None = None) -> None:
    """Raise LedgerError if the order cannot be covered. Called before the order is stored."""
    pid = conn.execute("SELECT portfolio_id FROM trades WHERE id = ?", (trade_id,)).fetchone()
    if pid is None:
        raise LedgerError(f"unknown trade {trade_id}")
    pid = pid[0]
    if side is Side.SELL:
        open_q, _ = position(conn, trade_id)
        free = open_q - reserved_qty(conn, trade_id)
        if qty > free:
            raise LedgerError(f"sell qty {qty} exceeds free position {free}")
        return
    cash = portfolio_cash(conn, pid) - reserved_cash(conn, pid)
    if order_type is OrderType.LIMIT:
        need = limit_price * qty
    else:
        if best_ask is None:
            raise LedgerError("market buy needs a reference ask to check cash")
        need = best_ask * qty
    if need > cash:
        raise LedgerError(f"insufficient free cash: need {need}, free {cash}")
