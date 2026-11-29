# Paper-trading app: status and handover (updated 2026-11-22)

## Location
- Project root: D:\Hermes\leap (not a git repo)
- Backend: backend/app (engine, store, feed, eod); tests in backend/tests
- Scripts: scripts/ (feed_record.py, replay_check.py, eod_* scripts). eod_stability.py is out of scope.
- Config: config/watchlist.txt (10 Nifty 50 keys, depth 5 full mode)
- Data: data/raw (captures), data/recordings (feed recordings), data/eod.db, data/paper.db, data/eod_probe
- Reference: docs/MarketDataFeed_v3.proto (official), docs/feed_findings.md, paper_trading_app_build_spec_v2.md

## Locked decisions
- No real orders in v1. Live orders are a separate, explicitly approved build later.
- Three portfolios: Momentum, Value, Swing/Tactical. Volume Scans later.
- Charges excluded in v1; all results labelled gross.
- Manual quantity with risk readout (1% default).
- Multi-day holding. Feed outages should not block the system; an outage only triggers a reconnect.
- Heartbeat: 10 s, provisional. Enabled only inside market hours. Tunable via a config parameter.
- Market hours: continuous trading 09:15–15:30 IST. No pre-open, post-close or closing-auction logic. Auction windows are out of scope.
- Order expiry at 15:30: DAY orders not executed by 15:30 are cancelled. GTT-style orders stay live for the next session.
- Benchmark: parked. Comparison uses daily closes from the EOD table.
- EOD: intraday/day endpoint, pulled at 16:30 IST on trading days. The historical endpoint is NOT used for this job. Stored in SQLite for the watchlist and held instruments. No BigQuery.
- Upstox token: user pastes it in the Telegram session each day. Held in memory only, never written to disk or the repo. Unattended-run token handling is deferred.
- Stops: auto-execute. Daily close stop evaluated at official close; exit next session as a limit with ~1% band below the stop, converted to market after 15 minutes. Stop changes stored as versioned rows; modification deferred.
- Flutter for the UI, when we get there.

## Verified facts (live, 17–18 Nov 2026)
- Historical days endpoint: 17 Nov close 1367.00 matched the auction print. Not available at 23:37 IST on 17 Nov; present by 11:21 IST on 18 Nov. Reference only; not used by the 16:30 job.
- Intraday days/1 is partial during the session; final only after the close.
- Feed 'full' mode: 5 levels for stocks (marketFF). Index uses indexFF (LTP only).
- Feed tick is 0.05 for RELIANCE. The instrument master's tick_size field is not the NSE tick; do not use it.
- Quiet stocks show long receive gaps that match exchange-time gaps. Use a feed heartbeat, not per-stock timeouts.

## Built and tested
- Session gate (21-22 Nov): feed/market_hours.py (IST window 09:15-15:30, NSE 2026 holiday list). Worker does not authorize or connect outside the window; closes the socket at 15:30. Matching still gated by feed NORMAL_OPEN. Tests: 88 passing (test_market_hours.py + gate test). Live verification pending: the holiday list is 2026 only and cross-checked from secondary sources (NSE page did not load); 15 Jan 2026 is in the list from InsightPier only.
- Matching engine (depth walk, market/limit, partial fills, book-validity guard).
- Order/execution store (append-only executions, idempotent snapshot apply, rollback).
- Feed adapter, freshness gate, worker (reconnect, resubscribe, heartbeat), recorder, session state.
- EOD collector (validation, idempotent store, CONFLICT detection, never substitutes prices).
- FastAPI endpoints: session token/status, portfolios, trades, orders, snapshots.
- Backend tests: 69 passing (21 Nov 2026).
- Replay gate (replay_check.py) and book-validity guard verified on the 18 Nov recording: 76,655 quotes OK, 1,154 crossed and 30 empty-book quotes refused, 0 crossed accepted.

## Next session: build order (agreed 22 Nov 2026)
1. Feed worker session gating to 09:15–15:30 IST; no pre-open reconnect churn.
2. 15:30 cutoff: cancel DAY orders, keep GTT-style orders.
3. Freshness gate at the feed boundary; threshold from measured gaps.
4. EOD job at 16:30 IST from the intraday/day endpoint.
5. DONE (tests only): stop engine. Intraday hard stop (LTP + depth exit), daily close stop (official close from eod.db, PENDING if missing), 15-minute close stop (completed candles only, close at or below stop, dedup per bucket, exit walks bid depth, NO_BOOK if no book). Versioned rules in stop_rules; CHECK widened to CANDLE15_CLOSE by an idempotent in-place migration in store.connect(). Wiring: runner quote path -> StopWiring.on_quote; reconnect -> handle_gap (breaks candles); 16:30 EodScheduler -> daily stops. Not verified live: the exit book is the current quote's depth, an interpretation of "first valid bid book after confirmation". Tests: 180 passing.
6. DONE (tests only): app/engine/risk.py. Position sizing (floor of 1% equity / risk per share, capped by free cash), planned risk per trade (entry - current stop, times qty; a stop above cost counts as zero risk), portfolio readout (cash, reserved, equity, open risk, 5% warning, positions from executions), unvalued positions excluded from equity, ring-fencing verified. Warning never blocks orders. Rule change: the FIRST stop on a position must sit below average cost; later moves may go above cost (locks a gain). Charges excluded in v1. Readout endpoint GET /portfolios/{id}/readout and live marks built 23 Nov: marks = last traded price of current-session quotes (app/feed/marks.py, fresh only; stale/missing -> position unvalued, never valued at cost). Tests: 199 passing.
7. Flutter UI.
Ask before any real-money or live-order step.

## Status (23 Nov 2026): backend build complete, tests only
Backend: 199 tests passing. Steps 1-6 of the build order are built and tested. Nothing has run against the live feed, a live trading day, or the real Upstox EOD endpoint. Flutter UI is next.

Decisions (23 Nov 2026):
- Daily stops read the official close from SQLite (eod.db), not BigQuery.
- 15-minute stop candles are built from live quotes (app/engine/candles.py). The intraday minutes/15 endpoint is for backfill and validation only.
- Stop triggers use the candle close or LTP. The bid book decides fills; exits are real market sell orders walking the bid book from the best bid down.
- A stop may be set before the buy fills (bracket style). It stays inactive until the position opens.
- The first stop on a position must sit below cost; later moves may go above cost.
- Marks = last traded price of fresh current-session quotes. Stale or missing marks leave the position unvalued.
- 15 Jan 2026 holiday is in the past. Muhurat is out of scope.

## Open items: LIVE-DAY verification (needs a real trading session)
1. Feed gating at the real 09:15 open and 15:30 close, including the first real session.
2. Heartbeat calibration (10 s is provisional) from full-session recordings.
3. Freshness gate against real frame rates; check it does not refuse during normal quiet periods.
4. 15:30 cutoff: DAY orders expire, GTC kept, on a live day.
5. 16:30 EOD finality: does the intraday days endpoint return the final close after 15:30? (20 Nov probe stored 0/100 rows for 15:45-16:30.)
6. Quote-to-stop wiring: intraday stops fire on live LTP, and 15-minute candles complete correctly across real gaps.
7. Marks freshness during live sessions, and readout values match the broker's view.
8. Stop logic validated only on RELIANCE on 17 Nov. Needs more symbols and days.

## Open items: BUILD (not yet built)
9. Flutter UI. Calls GET /portfolios/{id}/readout and the trade/order/stop endpoints. Token entry screen (Paresh pastes the token daily, or via Telegram until the UI exists).
10. Stop-change endpoint (POST a new stop version). Engine exists; no API route yet.
11. Order-placement endpoint for entries (buy with optional bracket stop). Store and checks exist; no route beyond POST /orders.
12. 15-minute close stop: no fallback for the next-session limit exit (limit converts to market after 15 min).
13. Daily close stop: next-session exit is recorded as a pending limit; nothing places or fills it yet.
14. Cancel-order endpoint, and surfacing NO_BOOK / PENDING_EOD_CONFIRMATION / unfilled-remainder alerts to the user.
15. Replay on a recorded day end to end (skipped 23 Nov: recordings are 15-145 MB and it would exceed the 5-minute limit).

## Open items: OPERATIONS
16. EOD scheduler runs inside the API process. It needs the token in memory on 16:30; if the backend restarted that day, the run is skipped and reported.
17. Unattended-run token handling is deferred. Current plan: paste the token in the app (or Telegram) each day.
18. Backend restart clears the runner and the token; the feed must be restarted by pasting the token.
19. Holiday calendar: 2027 list due end of December 2026. Until then, the worker and EOD scheduler fail closed from 1 Jan 2027.
20. Logging: no session-tagged or build-stamped logs for the paper app yet.

## Open items: DEFERRED (by decision)
21. Charge model (charges excluded in v1; results labelled gross).
22. Volume Scans portfolio (deferred). Portfolios: Momentum, Value, Swing/Tactical.
23. ATR-based stops and trailing-stop logic (spec: deferred).
24. Live order placement with a broker (separate, explicitly approved build; not started).

## Out of scope (do not work on)
- Closing auction (CAS) and pre-open auction mechanics.
- Crossed-book window 15:15–15:31 on 18 Nov. The guard refuses those quotes; root cause not investigated.
- eod_stability.py (KeyError on 20 Nov). Not used for the 16:30 job.
- Historical-endpoint comparison at 16:30.

## Known gaps in the data
- No clean opening-session recording (09:15–13:40 on 18 Nov).
- 20 Nov intraday snapshots stored 0 of 100 rows for 15:45–16:30; cause not investigated.
- Upstox after-market and opening-auction order types are not verified (not needed for v1).
