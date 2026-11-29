"""Tests for depth-walking matching. Uses a snapshot taken from a real
Upstox V3 'full' feed frame (RELIANCE, 2026-11-17 14:42 IST), not synthetic data.
"""

from decimal import Decimal

from app.engine.matching import (
    DepthSnapshot,
    Level,
    OrderType,
    Side,
    book_refusal,
    match_order,
)

D = Decimal

# Real RELIANCE 'full_d5' snapshot, first live_feed frame, 2026-11-17 14:42 IST.
RELIANCE_1442 = DepthSnapshot(
    snapshot_id="NSE_EQ|INE002A01018@1794906741562",
    instrument_key="NSE_EQ|INE002A01018",
    exchange_ts_ms=1794906741562,
    receive_ts_ms=1794906741832,
    bids=(
        Level(D("1367.7"), 407),
        Level(D("1367.6"), 1321),
        Level(D("1367.4"), 1335),
        Level(D("1367.3"), 747),
        Level(D("1367.2"), 434),
    ),
    asks=(
        Level(D("1367.8"), 307),
        Level(D("1367.9"), 640),
        Level(D("1368.0"), 2693),
        Level(D("1368.1"), 1299),
        Level(D("1368.2"), 1449),
    ),
)


def test_market_buy_walks_asks_lowest_first():
    r = match_order(Side.BUY, OrderType.MARKET, 1000, RELIANCE_1442)
    assert [(f.price, f.qty, f.level_index) for f in r.fills] == [
        (D("1367.8"), 307, 0),
        (D("1367.9"), 640, 1),
        (D("1368.0"), 53, 2),
    ]
    assert r.unfilled_qty == 0
    assert r.filled_qty == 1000


def test_market_sell_walks_bids_highest_first():
    r = match_order(Side.SELL, OrderType.MARKET, 500, RELIANCE_1442)
    assert [(f.price, f.qty) for f in r.fills] == [(D("1367.7"), 407), (D("1367.6"), 93)]
    assert r.unfilled_qty == 0


def test_market_buy_larger_than_displayed_depth_leaves_remainder():
    total_asks = sum(l.qty for l in RELIANCE_1442.asks)  # 6188
    r = match_order(Side.BUY, OrderType.MARKET, total_asks + 100, RELIANCE_1442)
    assert r.filled_qty == total_asks
    assert r.unfilled_qty == 100
    assert r.reason is None


def test_limit_buy_never_executes_above_limit():
    r = match_order(Side.BUY, OrderType.LIMIT, 1000, RELIANCE_1442, limit_price=D("1367.9"))
    assert all(f.price <= D("1367.9") for f in r.fills)
    assert r.filled_qty == 307 + 640
    assert r.unfilled_qty == 1000 - 947


def test_limit_sell_never_executes_below_limit():
    r = match_order(Side.SELL, OrderType.LIMIT, 1000, RELIANCE_1442, limit_price=D("1367.6"))
    assert all(f.price >= D("1367.6") for f in r.fills)
    # Eligible bids >= 1367.6 total 407 + 1321 = 1728, more than the order's 1000.
    assert r.filled_qty == 1000
    assert r.unfilled_qty == 0
    assert [f.price for f in r.fills] == [D("1367.7"), D("1367.6")]
    assert [f.qty for f in r.fills] == [407, 593]


def test_limit_below_best_ask_fills_nothing_and_reports_reason():
    r = match_order(Side.BUY, OrderType.LIMIT, 100, RELIANCE_1442, limit_price=D("1367.0"))
    assert r.fills == []
    assert r.unfilled_qty == 100
    assert r.reason == "NO_ELIGIBLE_DEPTH"
    assert r.avg_price is None


def test_avg_price_is_weighted_by_fills():
    r = match_order(Side.BUY, OrderType.MARKET, 1000, RELIANCE_1442)
    expected = (D("1367.8") * 307 + D("1367.9") * 640 + D("1368.0") * 53) / 1000
    assert r.avg_price == expected.quantize(D("0.0001"))


def test_empty_depth_reports_reason():
    empty = DepthSnapshot("x", "k", 0, 0, (), ())
    r = match_order(Side.BUY, OrderType.MARKET, 10, empty)
    assert r.fills == [] and r.reason == "BOOK_EMPTY"


def _book(bids, asks):
    return DepthSnapshot("s", "k", 0, 0,
                         tuple(Level(D(p), q) for p, q in bids),
                         tuple(Level(D(p), q) for p, q in asks))


def test_crossed_book_is_refused_with_no_fills():
    crossed = _book([("1364.1", 100)], [("1364.0", 100)])  # bid above ask
    r = match_order(Side.BUY, OrderType.MARKET, 50, crossed)
    assert r.fills == [] and r.reason == "BOOK_CROSSED" and r.unfilled_qty == 50


def test_locked_book_bid_equal_ask_is_refused():
    locked = _book([("1364.0", 100)], [("1364.0", 100)])  # bid == ask is not a valid book
    r = match_order(Side.SELL, OrderType.MARKET, 50, locked)
    assert r.fills == [] and r.reason == "BOOK_CROSSED"


def test_one_sided_book_is_refused():
    only_asks = _book([], [("1364.2", 100)])
    r = match_order(Side.BUY, OrderType.MARKET, 50, only_asks)
    assert r.fills == [] and r.reason == "BOOK_ONE_SIDED"
    only_bids = _book([("1364.1", 100)], [])
    r = match_order(Side.SELL, OrderType.MARKET, 50, only_bids)
    assert r.fills == [] and r.reason == "BOOK_ONE_SIDED"


def test_valid_book_is_not_refused():
    assert book_refusal(RELIANCE_1442) is None


def test_invalid_inputs_rejected():
    import pytest
    with pytest.raises(ValueError):
        match_order(Side.BUY, OrderType.MARKET, 0, RELIANCE_1442)
    with pytest.raises(ValueError):
        match_order(Side.BUY, OrderType.LIMIT, 10, RELIANCE_1442)
    with pytest.raises(ValueError):
        match_order(Side.BUY, OrderType.MARKET, 10, RELIANCE_1442, limit_price=D("1"))
