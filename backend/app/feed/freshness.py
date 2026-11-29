"""Quote freshness gate. Sits at the feed boundary; the matching engine never sees stale depth.

Rule: a quote is fresh if its local receive time is within max_age_ms of now.
If the feed has been silent longer than that during an open session, matching
is refused and the feed is reported stale. Threshold is configuration, set from
measured gaps (see scripts/feed_gap_report.py), not guessed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class FreshnessGate:
    max_age_ms: int

    def is_fresh(self, receive_ts_ms: int, now_ms: int) -> bool:
        age = now_ms - receive_ts_ms
        return 0 <= age <= self.max_age_ms

    def age_ms(self, receive_ts_ms: int, now_ms: int) -> int:
        return now_ms - receive_ts_ms


IST_OFFSET_MS = 5 * 3600_000 + 30 * 60_000

# Feed-level freshness. Provisional, tied to the worker heartbeat (worker.HEARTBEAT_S):
# if no frame of ANY kind arrives for this long during the session, matching is refused.
# Per-instrument silence does not count (quiet stocks are normal; see feed_findings.md).
FEED_MAX_AGE_MS = 10_000
FEED_STALE = "FEED_STALE"


def feed_is_stale(last_frame_ms: int | None, now_ms: int, max_age_ms: int = FEED_MAX_AGE_MS) -> bool:
    """True if the last frame of any kind is older than max_age_ms. No frame yet = stale."""
    if last_frame_ms is None:
        return True
    return (now_ms - last_frame_ms) > max_age_ms
def is_current_session_quote(exchange_ts_ms: int, receive_ts_ms: int) -> bool:
    """Reject depth whose exchange timestamp belongs to an earlier IST trading day.

    Observed 19 Nov: the first ~4,600 quotes after connect (09:00) carried 18 Nov
    exchange timestamps with crossed books. Receive-time freshness cannot catch this
    because the frames arrive just now; only the exchange day tells them apart.
    """
    ex_day = (exchange_ts_ms + IST_OFFSET_MS) // 86_400_000
    rx_day = (receive_ts_ms + IST_OFFSET_MS) // 86_400_000
    return ex_day == rx_day
