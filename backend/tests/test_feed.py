"""Feed adapter and freshness tests, using real frames captured 2026-11-18 (RELIANCE)."""

import base64
import json
from decimal import Decimal
from pathlib import Path

from app.feed.adapter import QuoteEvent, StatusEvent, parse_frame
from app.feed.freshness import FreshnessGate

FIX = Path(__file__).parent / "fixtures" / "reliance_frames.jsonl"


def _frames():
    for line in FIX.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        yield base64.b64decode(r["raw_b64"]), r["recv_ns"] // 1_000_000


def test_market_info_frame_is_status_event():
    events = []
    for raw, ms in _frames():
        events += parse_frame(raw, ms)
    statuses = [e for e in events if isinstance(e, StatusEvent)]
    assert len(statuses) == 1
    assert statuses[0].segment_status["NSE_EQ"] == "NORMAL_OPEN"


def test_live_frames_produce_quotes_with_decimal_prices():
    quotes = [e for raw, ms in _frames() for e in parse_frame(raw, ms) if isinstance(e, QuoteEvent)]
    # Fixture holds 2 live_feed frames (1 initial_feed + 1 market_info are skipped).
    assert len(quotes) == 2
    for q in quotes:
        assert isinstance(q.ltp, Decimal)
        assert q.instrument_key == "NSE_EQ|INE002A01018"
        # Depth from the feed is 5 levels in full mode.
        assert len(q.snapshot.bids) <= 5 and len(q.snapshot.asks) <= 5
        # Book is not crossed.
        assert q.snapshot.bids[0].price < q.snapshot.asks[0].price


def test_prices_are_on_nse_tick_grid():
    # NSE cash tick is 0.05 for RELIANCE. Every real level must sit on the grid.
    for raw, ms in _frames():
        for ev in parse_frame(raw, ms):
            if isinstance(ev, QuoteEvent):
                for lvl in ev.snapshot.bids + ev.snapshot.asks:
                    assert (lvl.price * 20) % 1 == 0, lvl.price


def test_snapshot_id_is_unique_per_update():
    ids = [e.snapshot.snapshot_id for raw, ms in _frames()
           for e in parse_frame(raw, ms) if isinstance(e, QuoteEvent)]
    assert len(ids) == len(set(ids))


def test_freshness_gate_boundary():
    g = FreshnessGate(max_age_ms=3000)
    assert g.is_fresh(receive_ts_ms=1000, now_ms=4000)      # age 3000 -> fresh
    assert not g.is_fresh(receive_ts_ms=1000, now_ms=4001)  # age 3001 -> stale
    assert not g.is_fresh(receive_ts_ms=5000, now_ms=4000)  # clock skew -> not fresh
