"""One price source for every screen (Watchlist and Positions).

Rule (agreed 28 Nov 2026):
- A price is LIVE when its trade happened within LIVE_WINDOW_MS of now. Feed ticks and REST
  quotes are both checked against this. REST carries last_trade_ms; the feed mark carries its
  exchange timestamp.
- Otherwise the price is the most recent trade on record: today's close after 15:30, or the last
  trading day's close on a Saturday, Sunday, holiday, or during a feed outage.
- If there is no trade on record at all, there is no price (None). Nothing is substituted.

Source order: feed mark (fresh) -> REST quote (fresh) -> REST last trade of today.
The UI shows only the price. `status` and `source` are for debugging and are not shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.feed.freshness import IST_OFFSET_MS

LIVE_WINDOW_MS = 60_000


@dataclass(frozen=True)
class Price:
    price: Decimal
    trade_ms: int
    status: str   # "live" or "close"
    source: str   # "feed", "rest"

    def as_dict(self) -> dict:
        return {"price": str(self.price), "trade_ms": self.trade_ms,
                "status": self.status, "source": self.source}


def ist_day(ms: int) -> int:
    return (ms + IST_OFFSET_MS) // 86_400_000


def resolve(now_ms: int, feed_mark: tuple[Decimal, int] | None,
            rest: dict | None) -> Price | None:
    """Pick the price to show.

    feed_mark: (price, exchange_ts_ms) from the feed, or None.
    rest:      {"ltp": str, "last_trade_ms": int|None} from the REST quote, or None.
    """
    today = ist_day(now_ms)

    # 1. Live feed tick.
    if feed_mark is not None:
        px, ts = feed_mark
        if now_ms - ts <= LIVE_WINDOW_MS:
            return Price(px, ts, "live", "feed")

    # 2. Live REST quote.
    if rest is not None and rest.get("ltp") is not None and rest.get("last_trade_ms") is not None:
        ts = rest["last_trade_ms"]
        px = Decimal(str(rest["ltp"]))
        if now_ms - ts <= LIVE_WINDOW_MS:
            return Price(px, ts, "live", "rest")
        # 3. Not live: the last trade of the most recent session (the close).
        cand = (px, ts, "rest")

    # Candidates for the close: the REST last trade and the feed's last tick (both are real trades).
    # The most recent one wins. This is today's close after 15:30, and on a Saturday or during a
    # feed outage it is the last trade of the last trading day (Friday's close), not a blank.
    closes = []
    if rest is not None and rest.get("ltp") is not None and rest.get("last_trade_ms") is not None:
        closes.append((Decimal(str(rest["ltp"])), rest["last_trade_ms"], "rest"))
    if feed_mark is not None:
        closes.append((feed_mark[0], feed_mark[1], "feed"))
    if not closes:
        return None
    px, ts, src = max(closes, key=lambda c: c[1])
    return Price(px, ts, "close", src)
