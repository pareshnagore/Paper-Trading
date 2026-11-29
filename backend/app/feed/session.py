"""Session state from feed status frames.

Only NORMAL_OPEN on the segment allows matching. Pre-open, closing auction and
closed states never produce fills. Status comes from the feed's market_info
frame, not from a hardcoded clock window. Holidays arrive as CLOSED states;
the feed is the source of truth, and this module treats anything other than
NORMAL_OPEN as 'no matching'.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MATCHABLE = {"NORMAL_OPEN"}


@dataclass
class SessionState:
    segment: str = "NSE_EQ"
    status: str | None = None          # last MarketStatus name seen
    status_ts_ms: int | None = None
    history: list[tuple[int, str]] = field(default_factory=list)

    def apply_status(self, segment_status: dict[str, str], ts_ms: int) -> None:
        new = segment_status.get(self.segment)
        if new is None:
            return  # frame does not mention our segment
        if new != self.status:
            self.history.append((ts_ms, new))
        self.status = new
        self.status_ts_ms = ts_ms

    @property
    def matchable(self) -> bool:
        return self.status in MATCHABLE
