"""Depth-walking paper matching engine (long-only cash equities).

Pure functions. No I/O, no Upstox types. Input is a normalised DepthSnapshot.
Rules follow paper_trading_app_build_spec_v2.md sections 6 and 7.

Assumptions recorded in every Fill so reports can show them:
- Fills consume displayed quantity only; no queue priority, no hidden liquidity.
- A snapshot is consumed at most once (idempotency is enforced by the caller
  via snapshot_id; this module only computes fills).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"


@dataclass(frozen=True)
class Level:
    price: Decimal
    qty: int


@dataclass(frozen=True)
class DepthSnapshot:
    snapshot_id: str            # unique per feed update; used for idempotency
    instrument_key: str
    exchange_ts_ms: int         # exchange timestamp of the update
    receive_ts_ms: int          # local receive timestamp
    bids: tuple[Level, ...]     # sorted high -> low
    asks: tuple[Level, ...]     # sorted low -> high


@dataclass(frozen=True)
class Fill:
    price: Decimal
    qty: int
    snapshot_id: str
    level_index: int            # which depth level was consumed (0 = best)


@dataclass
class MatchResult:
    fills: list[Fill] = field(default_factory=list)
    unfilled_qty: int = 0       # remainder NOT filled by this pass
    reason: str | None = None   # set when nothing could be matched

    @property
    def filled_qty(self) -> int:
        return sum(f.qty for f in self.fills)

    @property
    def avg_price(self) -> Decimal | None:
        q = self.filled_qty
        if q == 0:
            return None
        notional = sum(f.price * f.qty for f in self.fills)
        return (notional / Decimal(q)).quantize(Decimal("0.0001"))


BOOK_CROSSED = "BOOK_CROSSED"          # best bid >= best ask
BOOK_ONE_SIDED = "BOOK_ONE_SIDED"      # one side has no levels
BOOK_EMPTY = "BOOK_EMPTY"              # neither side has levels


def book_refusal(snapshot: DepthSnapshot) -> str | None:
    """Return a refusal reason if the book cannot be matched against, else None.

    Refused books are not evidence of liquidity: a crossed book (bid >= ask) or a
    one-sided book would let a paper fill land at a price no real market allowed.
    The caller must not treat a refusal as a market-order cancel; it should skip
    the snapshot and wait for the next valid one.
    """
    if snapshot.bids and snapshot.asks:
        if snapshot.bids[0].price >= snapshot.asks[0].price:
            return BOOK_CROSSED
        return None
    if snapshot.bids or snapshot.asks:
        return BOOK_ONE_SIDED
    return BOOK_EMPTY


def match_order(
    side: Side,
    order_type: OrderType,
    qty: int,
    snapshot: DepthSnapshot,
    limit_price: Decimal | None = None,
) -> MatchResult:
    """Match one pass of an order against one depth snapshot.

    Returns the fills produced and the remaining unfilled quantity.
    The caller decides what to do with the remainder (keep pending for LIMIT,
    cancel for MARKET, per the spec).
    """
    if qty <= 0:
        raise ValueError("qty must be positive")
    if order_type is OrderType.LIMIT and limit_price is None:
        raise ValueError("LIMIT order requires limit_price")
    if order_type is OrderType.MARKET and limit_price is not None:
        raise ValueError("MARKET order must not carry limit_price")

    refusal = book_refusal(snapshot)
    if refusal is not None:
        # Defence in depth: no fills from an invalid book. The store checks this
        # first and does not mark the snapshot processed, so this is not reached there.
        return MatchResult(unfilled_qty=qty, reason=refusal)

    if side is Side.BUY:
        levels = snapshot.asks  # consume lowest ask first
        eligible = (
            (i, lvl) for i, lvl in enumerate(levels)
            if order_type is OrderType.MARKET or lvl.price <= limit_price  # type: ignore[operator]
        )
    else:
        levels = snapshot.bids  # consume highest bid first
        eligible = (
            (i, lvl) for i, lvl in enumerate(levels)
            if order_type is OrderType.MARKET or lvl.price >= limit_price  # type: ignore[operator]
        )

    result = MatchResult()
    remaining = qty
    for idx, lvl in eligible:
        if remaining == 0:
            break
        if lvl.qty <= 0:
            continue
        take = min(remaining, lvl.qty)
        result.fills.append(Fill(lvl.price, take, snapshot.snapshot_id, idx))
        remaining -= take

    result.unfilled_qty = remaining
    if not result.fills:
        result.reason = (
            "NO_ELIGIBLE_DEPTH" if levels else "EMPTY_DEPTH"
        )
    return result
