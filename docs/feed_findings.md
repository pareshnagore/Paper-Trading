# Feed findings (measured 2026-11-18, market open)

- Frame rate: Nifty 50 index ticks ~every 100 ms (p50 100 ms, p95 114 ms, max 216 ms).
- Stock quote gaps are long in quiet periods: RELIANCE p50 0.9 s, p95 2.8 s, max 3.1 s;
  TCS p50 2.0 s, p95 4.0 s, max 5.5 s.
- Long gaps match exchange-timestamp gaps (no trades / no depth change), so they are
  quiet markets, not feed loss.

## Freshness rule (decided)
- Feed heartbeat = any frame from the socket (index ticks make this reliable).
  Feed dead when no frame for N seconds (N to be set from the heartbeat distribution,
  expected well under 1 s during market hours).
- Stock depth is NOT stale just because it did not change. A quote is only "stale"
  if the heartbeat is dead. Matching against an unchanged book is correct.
- Open question: whether to also refuse matching when the instrument's last update is
  older than a limit. Not decided; measure over a full session first.

## Nifty benchmark (parked, 2026-11-18)
- Removed from the live subscription list. Benchmark comparison will use daily closes
  (EOD path), not live index ticks. Revisit when a portfolio is worth measuring.
- The index adapter path (IndexEvent) stays: tested, harmless, and not subscribed.

## Session 2026-11-18 13:40-15:40 IST (10 stocks, recording 20261118T081001Z.jsonl)
- 33,186 frames. Any-frame gap distribution (ms): p50=102, p90=303, p99=700, p99.9=3002.
- Gaps > 5 s: 5. Gaps > 10 s: 5. Gaps > 30 s: 4 (283 s, 93 s, 54 s, 502 s).
- Frame types around each long gap: market_info (type 2) bursts after reconnect, so
  the worker did reconnect each time. Earlier logging showed only one "feed error" line,
  so reconnects were silent. Now logged.
- Quiet-stock gaps (per instrument) are normal; the long per-stock gaps all coincide with
  feed-level outages, not with quiet trading.

## Heartbeat threshold (provisional): 10 s
- Above normal any-frame p99.9 (3 s), so normal quiet periods do not trigger it.
- Catches all 5 observed outages (>10 s). Not yet confirmed on a second session.
- Worker now forces a reconnect after 10 s of silence and logs every connect/disconnect.
- Open: confirm on a second full session (opening auction to close) before freezing.
- Open: the 502 s outage ended at 15:15 IST; cause unknown (feed-side or network).
