"""Stop engine: versioned stop rules, trigger evaluation, simulated exits.

Rules (STATUS.md + spec section 7):
- One active stop rule per trade (intraday hard OR daily close, never both).
- Stop changes append a new version; the old row is marked superseded, nothing else changes.
- INTRADAY_HARD: LTP at or below the stop triggers. Trigger is recorded separately
  from the simulated exit. The exit is a market sell walking bid depth; any unfilled
  remainder is cancelled and reported (the position may stay partly open).
- DAILY_CLOSE: evaluated once from the official close in eod_bars. Missing close ->
  PENDING_EOD_CONFIRMATION, no substitute price. A breach schedules a next-session
  limit exit 1% below the stop, converted to market after 15 minutes.
- The 15-minute candle stop is NOT implemented here (needs a candle builder).
"""

from __future__ import annotations

from decimal import Decimal

from app.engine.matching import DepthSnapshot, Level

D0 = Decimal("0")
DAILY_LIMIT_BAND = Decimal("0.01")   # 1% below the stop for the next-session limit exit
INTRADAY = "INTRADAY_HARD"
DAILY = "DAILY_CLOSE"
CANDLE15 = "CANDLE15_CLOSE"
TRAILING = "TRAILING_GAP"
KINDS = (INTRADAY, DAILY, CANDLE15, TRAILING)


class StopError(ValueError):
    pass


def validate_stop(kind: str, stop_price: Decimal, avg_cost: Decimal | None,
                  initial: bool = True) -> None:
    """A stop must be a positive price. The first stop on a position must sit below average cost.

    A later version may sit at or above cost (it locks a gain); moving a stop up is allowed.
    A trailing stop is not validated here: its trigger is derived from the live price, so it can
    legitimately sit above cost (see trailing_trigger).
    """
    if kind not in KINDS:
        raise StopError(f"unsupported stop kind {kind}")
    if stop_price <= D0:
        raise StopError("stop price must be positive")
    if initial and avg_cost is not None and stop_price >= avg_cost:
        raise StopError(f"initial long stop {stop_price} must be below average cost {avg_cost}")


def trailing_trigger(high: Decimal, gap: Decimal) -> Decimal:
    """Trigger of a trailing stop: the high-water mark minus the gap.

    The gap is in rupees per share and must be smaller than the high, so the trigger is always
    positive and always below the high. The stop only ever moves up (the caller keeps the high).
    """
    if gap <= D0:
        raise StopError("a trailing stop needs a positive gap")
    if gap >= high:
        raise StopError(f"trailing gap {gap} must be smaller than the price {high}")
    return high - gap


def intraday_triggered(ltp: Decimal, stop_price: Decimal) -> bool:
    """LTP at or below the stop. Trigger rule per spec section 7 (LTP crossing)."""
    return ltp <= stop_price


def daily_breached(official_close: Decimal, stop_price: Decimal) -> bool:
    """Official close at or below the stop confirms the exit condition."""
    return official_close <= stop_price


def candle_breached(candle_close: Decimal, stop_price: Decimal) -> bool:
    """A COMPLETED 15-minute candle whose close is at or below the stop confirms the exit.

    Callers must pass only completed candles (candles.CandleBuilder guarantees this).
    """
    return candle_close <= stop_price


def next_session_limit(stop_price: Decimal) -> Decimal:
    """Limit for the next-session exit: 1% below the stop, rounded down to 0.05 tick."""
    raw = stop_price * (Decimal("1") - DAILY_LIMIT_BAND)
    return (raw / Decimal("0.05")).to_integral_value(rounding="ROUND_FLOOR") * Decimal("0.05")


def simulate_market_sell(qty: int, snapshot: DepthSnapshot) -> dict:
    """Walk bid depth for a market sell. Returns fills and the unfilled remainder.

    Refuses to run on a book that is crossed, one-sided or empty (no fills).
    """
    from app.engine.matching import book_refusal
    refusal = book_refusal(snapshot)
    if refusal is not None:
        return {"fills": [], "filled_qty": 0, "unfilled_qty": qty, "reason": refusal}
    remaining = qty
    fills = []
    for idx, lvl in enumerate(snapshot.bids):
        if remaining == 0:
            break
        if lvl.qty <= 0:
            continue
        take = min(remaining, lvl.qty)
        fills.append({"price": str(lvl.price), "qty": take, "level_index": idx})
        remaining -= take
    filled = qty - remaining
    return {"fills": fills, "filled_qty": filled, "unfilled_qty": remaining,
            "reason": None if remaining == 0 else "INSUFFICIENT_BID_DEPTH"}
