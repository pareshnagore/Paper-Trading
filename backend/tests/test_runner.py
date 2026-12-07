"""Feed runner routing: status gate, prior-day gate, and fail-safe error handling.

No network: handle_event is pure routing. The threaded lifecycle is exercised by
a fake worker in test_runner_lifecycle.
"""

import asyncio
from decimal import Decimal as D

from app.engine.matching import DepthSnapshot, Level
from app.feed.adapter import QuoteEvent, StatusEvent
from app.feed.runner import FeedRunner
from app.feed.freshness import IST_OFFSET_MS
from tests.conftest import KEY

DAY = 86_400_000
NOW_IST_DAY_MS = 20_000 * DAY  # arbitrary "today" in epoch ms, aligned to IST day start below
TODAY_0930 = 20_000 * DAY - IST_OFFSET_MS + 9 * 3600_000 + 30 * 60_000  # 09:30 IST on that day


def _snap(ex_ms, rx_ms):
    return DepthSnapshot(snapshot_id=f"{KEY}@{ex_ms}@{rx_ms}", instrument_key=KEY,
                         exchange_ts_ms=ex_ms, receive_ts_ms=rx_ms,
                         bids=(Level(D("1400.00"), 10),), asks=(Level(D("1400.05"), 10),))


def _quote(ex_ms, rx_ms):
    return QuoteEvent(KEY, ex_ms, rx_ms, D("1400.00"), _snap(ex_ms, rx_ms))


def _runner(calls):
    def matcher(key, snap):
        calls.append((key, snap.snapshot_id))
        return {"orders_checked": 0}
    return FeedRunner("t" * 40, [KEY], matcher, health=None)


def _open(r):
    r.handle_event(StatusEvent({"NSE_EQ": "NORMAL_OPEN"}, TODAY_0930))


def test_no_matching_before_normal_open():
    calls = []
    r = _runner(calls)
    assert r.handle_event(_quote(TODAY_0930, TODAY_0930)) is None
    assert calls == []


def test_matching_after_normal_open_on_current_day():
    calls = []
    r = _runner(calls)
    _open(r)
    r.handle_event(_quote(TODAY_0930, TODAY_0930))
    assert len(calls) == 1


def test_prior_day_exchange_timestamp_dropped_even_when_open():
    calls = []
    r = _runner(calls)
    _open(r)
    stale_ex = TODAY_0930 - DAY  # exchange stamp from the previous IST day
    r.handle_event(_quote(stale_ex, TODAY_0930))
    assert calls == []


def test_closing_status_stops_matching():
    calls = []
    r = _runner(calls)
    _open(r)
    r.handle_event(StatusEvent({"NSE_EQ": "CLOSING_START"}, TODAY_0930 + 1))
    r.handle_event(_quote(TODAY_0930, TODAY_0930))
    assert calls == []


def test_index_events_never_match():
    from app.feed.adapter import IndexEvent
    calls = []
    r = _runner(calls)
    _open(r)
    r.handle_event(IndexEvent("NSE_INDEX|Nifty 50", TODAY_0930, TODAY_0930, D("22000")))
    assert calls == []


def test_matcher_exception_does_not_escape_on_event():
    def boom(key, snap):
        raise RuntimeError("db down")
    r = FeedRunner("t" * 40, [KEY], boom, health=None)
    _open(r)
    # _on_event must swallow the error so the feed keeps running.
    asyncio.run(r._on_event(_quote(TODAY_0930, TODAY_0930)))


def test_trigger_hook_runs_before_matcher_with_ltp():
    """A trigger must activate on the same quote before matching, using the feed's LTP."""
    order = []

    def matcher(key, snap):
        order.append("match")
        return {}

    def trig(key, ltp):
        order.append(("trigger", key, str(ltp)))

    r = FeedRunner("t" * 40, [KEY], matcher, health=None, trigger_hook=trig)
    _open(r)
    asyncio.run(r._on_event(_quote(TODAY_0930, TODAY_0930)))
    assert order[0][0] == "trigger" and order[0][1] == KEY
    assert order[-1] == "match"


def test_trigger_hook_failure_does_not_block_matching():
    def trig(key, ltp):
        raise RuntimeError("trigger store down")

    matched = []
    r = FeedRunner("t" * 40, [KEY], lambda k, s: matched.append(k) or {}, health=None,
                   trigger_hook=trig)
    _open(r)
    asyncio.run(r._on_event(_quote(TODAY_0930, TODAY_0930)))
    assert matched == [KEY]
