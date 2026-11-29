"""15-minute candle builder from live quotes (IST-aligned buckets).

Pure logic. A bucket is COMPLETE only when a quote arrives in a later bucket
(or the session closes). Gaps are not filled: a bucket with no quotes is absent,
and the caller must not treat an absent or incomplete bucket as a completed candle
(spec section 7, 15-minute close SL).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.feed.freshness import IST_OFFSET_MS

BUCKET_MS = 15 * 60 * 1000


@dataclass
class Candle:
    instrument_key: str
    bucket_start_ms: int      # IST-aligned 15-minute start, epoch ms
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    ticks: int


def bucket_start(ts_ms: int) -> int:
    """Start of the 15-minute bucket containing ts_ms, aligned to IST wall-clock quarters."""
    local = ts_ms + IST_OFFSET_MS
    return (local // BUCKET_MS) * BUCKET_MS - IST_OFFSET_MS


class CandleBuilder:
    """Accumulates LTP ticks per instrument. Emits the previous bucket when a new one starts.

    A bucket is emitted as complete only if no feed gap (reset) happened inside it.
    A gap marks the in-progress bucket as broken; it is dropped, never emitted.
    """

    def __init__(self) -> None:
        self._open: dict[str, Candle] = {}
        self._broken: set[str] = set()   # instruments whose current bucket saw a gap

    def add(self, instrument_key: str, ts_ms: int, ltp: Decimal) -> Candle | None:
        """Add one tick. Returns the COMPLETED candle for the previous bucket, if any."""
        b = bucket_start(ts_ms)
        cur = self._open.get(instrument_key)
        if cur is None:
            self._open[instrument_key] = Candle(instrument_key, b, ltp, ltp, ltp, ltp, 1)
            return None
        if b == cur.bucket_start_ms:
            cur.high = max(cur.high, ltp)
            cur.low = min(cur.low, ltp)
            cur.close = ltp
            cur.ticks += 1
            return None
        if b < cur.bucket_start_ms:
            return None  # late tick for a finished bucket: ignored, never rewrites history
        done = cur
        self._open[instrument_key] = Candle(instrument_key, b, ltp, ltp, ltp, ltp, 1)
        if instrument_key in self._broken:
            self._broken.discard(instrument_key)
            return None  # the finished bucket had a feed gap: not a completed candle
        return done

    def open_candle(self, instrument_key: str) -> Candle | None:
        """The bucket still in progress. Never a completed candle."""
        return self._open.get(instrument_key)

    def reset(self, instrument_key: str) -> None:
        """A feed gap: discard the in-progress bucket and mark the next completion as broken."""
        self._open.pop(instrument_key, None)
        self._broken.add(instrument_key)
