"""Live marks: last traded price per instrument, from current-session quotes only.

A mark is valid only while it is fresh. A stale or missing mark is reported as None so
the readout shows the position as unvalued rather than valuing it at an old price.
Marks come from the feed runner's quote path; nothing else writes here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from decimal import Decimal

from app.feed.freshness import FEED_MAX_AGE_MS


@dataclass(frozen=True)
class Mark:
    price: Decimal
    ts_ms: int


class MarkBook:
    def __init__(self, max_age_ms: int = FEED_MAX_AGE_MS) -> None:
        self._marks: dict[str, Mark] = {}
        self._lock = threading.Lock()
        self.max_age_ms = max_age_ms

    def update(self, instrument_key: str, price: Decimal, ts_ms: int) -> None:
        with self._lock:
            cur = self._marks.get(instrument_key)
            if cur is not None and ts_ms < cur.ts_ms:
                return  # out-of-order tick: never move a mark backwards
            self._marks[instrument_key] = Mark(price, ts_ms)

    def latest(self, instrument_key: str) -> tuple[Decimal, int] | None:
        """Last tick (price, exchange_ts_ms) regardless of age, or None if never seen.
        The price service decides whether it is live, or a close from today."""
        with self._lock:
            m = self._marks.get(instrument_key)
        return None if m is None else (m.price, m.ts_ms)

    def get(self, instrument_key: str, now_ms: int) -> Decimal | None:
        """Fresh mark or None. None covers: never seen, or older than the freshness limit."""
        with self._lock:
            m = self._marks.get(instrument_key)
        if m is None or now_ms - m.ts_ms > self.max_age_ms:
            return None
        return m.price

    def snapshot(self, now_ms: int) -> dict[str, str | None]:
        return {k: (None if now_ms - m.ts_ms > self.max_age_ms else str(m.price))
                for k, m in list(self._marks.items())}
