"""Upstox V3 feed adapter: protobuf frame -> provider-independent event.

Keeps Upstox payload details out of the matching engine (spec section 6).
Only live_feed frames carrying a full feed are converted. Everything else
(market_info, initial_feed) is returned as a status event.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.feed import MarketDataFeed_v3_pb2 as pb
from app.engine.matching import DepthSnapshot, Level


@dataclass(frozen=True)
class QuoteEvent:
    instrument_key: str
    exchange_ts_ms: int       # ltpc.ltt (exchange trade time) or frame currentTs
    receive_ts_ms: int        # local receive time, supplied by caller
    ltp: Decimal
    snapshot: DepthSnapshot   # depth as delivered (5 levels in 'full' mode)


@dataclass(frozen=True)
class IndexEvent:
    instrument_key: str       # e.g. NSE_INDEX|Nifty 50
    exchange_ts_ms: int
    receive_ts_ms: int
    ltp: Decimal


@dataclass(frozen=True)
class StatusEvent:
    segment_status: dict[str, str]   # segment -> MarketStatus name
    ts_ms: int


def _dec(x: float) -> Decimal:
    # Prices arrive as IEEE doubles. Round to paise-level via string repr.
    return Decimal(str(x))


def parse_frame(raw: bytes, receive_ts_ms: int):
    """Return a list of QuoteEvent / StatusEvent for one websocket message."""
    fr = pb.FeedResponse()
    fr.ParseFromString(raw)

    if fr.type == pb.Type.market_info:
        status = {seg: pb.MarketStatus.Name(v) for seg, v in fr.marketInfo.segmentStatus.items()}
        return [StatusEvent(status, int(fr.currentTs) if fr.currentTs else receive_ts_ms)]

    if fr.type != pb.Type.live_feed:
        return []

    out = []
    for key, feed in fr.feeds.items():
        if feed.WhichOneof("FeedUnion") != "fullFeed":
            continue  # only 'full' mode is used by this app
        if feed.fullFeed.WhichOneof("FullFeedUnion") != "marketFF":
            # Index instruments (e.g. Nifty 50) carry LTPC/OHLC only, no depth.
            idx = feed.fullFeed.indexFF
            if idx.ltpc.ltp:
                out.append(IndexEvent(key, int(idx.ltpc.ltt or fr.currentTs),
                                      receive_ts_ms, _dec(idx.ltpc.ltp)))
            continue
        ff = feed.fullFeed.marketFF
        bids = tuple(Level(_dec(q.bidP), int(q.bidQ)) for q in ff.marketLevel.bidAskQuote if q.bidQ > 0)
        asks = tuple(Level(_dec(q.askP), int(q.askQ)) for q in ff.marketLevel.bidAskQuote if q.askQ > 0)
        ltt = int(ff.ltpc.ltt) if ff.ltpc.ltt else int(fr.currentTs)
        snap = DepthSnapshot(
            snapshot_id=f"{key}@{ltt}@{receive_ts_ms}",
            instrument_key=key,
            exchange_ts_ms=ltt,
            receive_ts_ms=receive_ts_ms,
            bids=bids,
            asks=asks,
        )
        out.append(QuoteEvent(key, ltt, receive_ts_ms, _dec(ff.ltpc.ltp), snap))
    return out
