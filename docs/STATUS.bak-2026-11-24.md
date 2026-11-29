# Paper-trading app: status and handover (updated 2026-11-23, 21:12 IST)

> **READ FIRST.** This file is the source of truth; Hindsight notes can be stale.
> - Last trading session: Mon 23 Nov 2026 (live feed 09:15:01 to 15:30). Next trading day: Tue 25 Nov 2026 (24 Nov is a holiday per the backend list; verify against the official NSE list before relying on it).
> - Backend: 278 tests pass (after the trigger build). Start with backend/run_api.bat (0.0.0.0:8000). The token is cleared on every restart; paste it on the phone's Session tab each morning.
> - Phone: not connected at the 23 Nov close. The APK with the 23 Nov Flutter changes is NOT installed. Install with adb install -r after reconnecting (USB debugging on).
> - Open findings: 20 Nov 3-hour in-session silence (cause unknown); 19 and 23 Nov crossed books (guard refuses; root cause not found); 23 Nov 09:52 feed outage (cause unknown).
> - Stale items to ignore if seen elsewhere: "24 Nov live session", "199 tests", "249 tests", "Straitly 401 blocker" (resolved).

## 23 Nov 2026 late evening update (21:12 IST; supersedes earlier notes where they conflict)
- Backend restarted at 18:0x and 18:2x to load new code. 278 backend tests pass; Flutter 8 client tests pass; analyze clean.
- 23 Nov EOD COLLECTED via POST /eod/run/2026-11-23 at 18:24 IST: 18 of 18 instruments SAVED from upstox_intraday_days, all dated 2026-11-23 (eod.db, eod_bars). No stop was due. EOD finality (the final close does not change after 15:30) is NOT verified; the candle was fetched after 15:30.
- Trigger BUY built, backend and app: WAITING_TRIGGER status; trigger_price column (orders table rebuilt by an idempotent migration, verified on a copy of the live DB); LTP-driven activation in the feed runner before matching (trigger_hook); cash re-checked at activation (REJECTED with TRIGGER_CASH reason if short); limit must be at or above the trigger (backend 422; app greys the button); DAY triggers expire at the 15:30 cutoff. Tests: tests/test_trigger.py (13), runner hook tests (2). NOT run against live LTP.
- Order edit built: backend PATCH /orders/{id}; app Edit on unfilled pending LIMIT orders. Tests: tests/test_order_edit.py (8).
- Feed subscriptions: runner subscribes the config watchlist, every DB watchlist symbol, and every instrument with an active order. This fixes the INDHOTEL and ABFRL non-fill cause. Tests: tests/test_subscribe_keys.py (3). NOT verified on live ticks; confirm on 25 Nov that both keys are subscribed and quotes arrive.
- Orders endpoint returns validity. Flutter: one order list across portfolios with a portfolio tag; order sheet defaults to the watchlist's portfolio; DAY/GTC picker; change and % change hidden when missing.
- Open orders at 21:12: INDHOTEL GTC BUY 100 @ 910.5 (PENDING, 0 fills); ABFRL GTC BUY 1000 @ 38 (PENDING, 0 fills; a test order, cancel or re-place at the intended price).
- 25 Nov checks to run: (1) token paste, feed runs; (2) INDHOTEL and ABFRL in the subscribed set and ticks arrive; (3) scripts/live_check.py; (4) trigger test with a trigger well above price (waits) and the UI greyed case; (5) 15:30 cutoff with a DAY trigger; (6) scripts/recorder_check.py after close.
- Not done: phone APK install; watchlist drag-reorder (not built); quote-to-stop on live LTP (no stop triggered); 16:30 EOD finality on a live day.


## Location
- Project root: D:\Hermes\leap (not a git repo)
- Backend: backend/app (engine, store, feed, eod); tests in backend/tests
- Run tests: `D:/Hermes/leap/.venv/Scripts/python.exe -m pytest -q` from backend/
- Scripts: scripts/ (feed_record.py, replay_check.py, eod_* scripts). eod_stability.py is out of scope.
- Config: config/watchlist.txt (10 Nifty 50 keys, depth 5 full mode)
- Data: data/raw, data/recordings (feed recordings, 15-145 MB each), data/eod.db, data/paper.db, data/eod_probe
- Reference: docs/MarketDataFeed_v3.proto (official), docs/feed_findings.md, paper_trading_app_build_spec_v2.md
- Progress log per chat: docs/progress.md

## Locked decisions
- No real orders in v1. Live orders are a separate, explicitly approved build later.
- Three portfolios: Momentum, Value, Swing/Tactical. Volume Scans deferred.
- Charges excluded in v1; all results labelled gross.
- Multi-day holding. A feed outage only triggers a reconnect; it does not block the system.
- Market hours: continuous trading 09:15–15:30 IST. No pre-open, post-close or closing-auction logic.
- Order expiry at 15:30: DAY orders are cancelled; GTC orders stay live.
- EOD: Upstox intraday/day endpoint, pulled at 16:30 IST on trading days. Stored in SQLite (eod.db) for the watchlist and held instruments. No BigQuery. Historical endpoint is reference only.
- Upstox token: pasted each day (app or Telegram). Held in memory only; never written to disk or the repo. Unattended-run token handling deferred.
- Daily close stop reads the official close from eod.db. Missing close = PENDING, never a substitute price.
- 15-minute stop candles are built from live quotes (app/engine/candles.py). The intraday minutes/15 endpoint is for backfill and validation only.
- Stop triggers use the candle close (15-minute) or LTP (intraday). The bid book decides fills. Exits are real market sell orders walking the bid book from the best bid down.
- One active stop rule per trade. Stop changes are stored as versioned rows.
- A stop may be set before the buy fills (bracket style). It stays inactive until the position opens.
- The first stop on a position must sit below cost. Later moves may go above cost (locks a gain).
- Marks = last traded price of fresh current-session quotes. Stale or missing marks leave the position unvalued, never valued at cost.
- Position sizing: 1% of equity risk per trade by default, floored, capped by free cash. Manual quantity entry allowed.
- Open-risk warning at 5% of equity; warnings never block orders in v1.
- Flutter for the UI.

## Facts verified live (17–18 Nov 2026)
- Historical days endpoint: 17 Nov close 1367.00 matched the auction print. Available by 11:21 IST on 18 Nov. Reference only.
- Intraday days/1 is partial during the session; final only after the close (finality after 15:30 not yet verified, see open items).
- Feed 'full' mode: 5 levels for stocks (marketFF). Index uses indexFF (LTP only).
- Feed tick is 0.05 for RELIANCE. The instrument master's tick_size field is not the NSE tick; do not use it.
- Quiet stocks show long receive gaps that match exchange-time gaps. Use a feed heartbeat, not per-stock timeouts.
- Replay gate on the 18 Nov recording: 76,655 quotes OK; 1,154 crossed and 30 empty-book quotes refused; 0 crossed accepted.

## Built and tested (backend: 249 tests passing, 23 Nov 2026)
Tests only. Nothing has run against the live feed, a live trading day, or the real Upstox EOD endpoint.
- Session gate: feed/market_hours.py. IST window 09:15–15:30, NSE 2026 holiday list. Worker does not connect outside the window; closes the socket at 15:30.
- Matching engine: depth walk, market/limit, partial fills, book-validity guard (engine/matching.py).
- Order and execution store: append-only executions and audit log (triggers), idempotent snapshot apply, rollback (store/store.py).
- 15:30 cutoff: expire DAY orders, keep GTC, idempotent; startup sweep for the last cutoff (store/cutoff.py).
- Freshness gate at the snapshot boundary: feed_is_stale, 10 s provisional, fails closed (feed/freshness.py).
- Feed adapter, worker (reconnect, resubscribe, heartbeat, reconnect hook), recorder, session state.
- Feed runner (feed/runner.py): one worker in a background thread; routes quotes to matching, intraday stop check, candle builder, and marks. Stop and mark failures are isolated from matching.
- EOD collector (validation, idempotent store, CONFLICT detection, never substitutes prices) and 16:30 intraday job (eod/intraday_job.py). Scheduler inside the API (eod/scheduler.py): retries PENDING daily stops every 5 min until the next open; skips and reports when no token.
- Stop engine: stops.py (rules, 1% next-session limit, candle and LTP triggers), stop_eval.py (intraday, 15-minute, daily evaluators; exits are real sell orders), stop_store.py (versioned rules), stop_wiring.py (quote, gap and EOD wiring). Tables stop_rules and stop_triggers. CHECK widened to CANDLE15_CLOSE by an idempotent in-place migration in store.connect().
- Candle builder: candles.py. IST-aligned 15-minute buckets; a bucket with a feed gap is never emitted.
- Risk engine: engine/risk.py. Sizing, planned risk per trade, portfolio readout, 5% warning, ring-fencing.
- Live marks: feed/marks.py (fresh only).
- FastAPI endpoints: session token/status, portfolios, portfolio readout, trades, orders, snapshots, order and order status.

## Open items: LIVE-DAY verification (needs a real trading session)
1. Feed gating at the real 09:15 open and 15:30 close, including the first real session.
2. Heartbeat calibration. Measured 23 Nov with scripts/feed_gap_report.py, in-session only (09:15-15:30 IST): 20 Nov p99.9 = 0.73 s, 18 Nov p99.9 = 3.0 s; max excluding edge gaps is 3 s (the 282 s gap on 18 Nov starts at 15:15, the crossed-book window). Data minimum 2 x p99.9 = 7 s. DECISION (23 Nov, provisional): keep 10 s, a margin over the measured data. Re-check on the first live session with the same script.
3. Freshness gate against real frame rates: confirm it does not refuse during normal quiet periods.
4. 15:30 cutoff: DAY orders expire, GTC kept, on a live day.
5. 16:30 EOD finality: does the intraday days endpoint return the final close after 15:30? The 20 Nov probe stored 0 of 100 rows for 15:45–16:30.
6. Quote-to-stop wiring: intraday stops fire on live LTP, and 15-minute candles complete correctly across real gaps.
7. Marks freshness during live sessions; readout matches the broker's view.
8. Stop logic validated only on RELIANCE, 17 Nov. Needs more symbols and days.
9. Exit book interpretation: the 15-minute exit uses the bid book of the quote that completed the candle. Confirm this is the intended reading.

## Open items: BUILD (not yet built)
10. PARTIAL 23 Nov: leap_ui/ built (token gate, Dashboard with positions and stop change, Trade entry with bracket stop, Orders with cancel, Alerts). Analyze clean, 6 client tests, debug APK builds. NOT run on device or live feed. Missing spec screens: watchlist, trade journal, analytics, positions as own tab.
11. DONE 23 Nov: POST /trades/{id}/stops (new stop version; earlier version superseded).
12. DONE 23 Nov: POST /orders accepts an optional `stop` (BUY only). Stop is validated before the order is stored; if attaching it fails, the order is cancelled.
13. 15-minute close stop: no fallback for the next-session limit exit (limit converts to market after 15 min).
14. Daily close stop: the next-session exit is recorded as a pending limit; nothing places or fills it yet.
15. DONE 23 Nov: POST /orders/{id}/cancel (keeps fills; 404 unknown, 409 not active). GET /alerts returns no_book_exits, pending_eod_confirmation, unfilled_remainders. Still open: no retry for NO_BOOK exits (see residual risks).
16. End-to-end replay on a recorded day (skipped 23 Nov: recordings are 15–145 MB and would exceed the 5-minute limit).

## Open items: OPERATIONS
17. EOD scheduler runs inside the API process. It needs the token in memory at 16:30; if the backend restarted that day, the run is skipped and reported.
18. Unattended-run token handling deferred. Current plan: paste the token each day.
19. A backend restart clears the runner and the token; the feed must be restarted by pasting the token.
20. Holiday calendar: 2027 list due end of December 2026. Until then the worker and EOD scheduler fail closed from 1 Jan 2027.
21. Logging: no session-tagged or build-stamped logs for the paper app yet.

## Open items: DEFERRED (by decision)
22. Charge model (charges excluded in v1; results labelled gross).
23. Volume Scans portfolio (deferred).
24. ATR-based stops and trailing-stop logic (deferred in spec).
25. Live order placement with a broker (separate, explicitly approved build; not started).

## Out of scope (do not work on)
- Closing auction (CAS) and pre-open auction mechanics.
- Crossed-book window 15:15–15:31 on 18 Nov. The guard refuses those quotes; root cause not investigated.
- eod_stability.py (KeyError on 20 Nov). Not used for the 16:30 job.
- Historical-endpoint comparison at 16:30.

## Known gaps in the data
- No clean opening-session recording (09:15–13:40 on 18 Nov).
- 20 Nov intraday snapshots stored 0 of 100 rows for 15:45–16:30; cause not investigated.
- Upstox after-market and opening-auction order types are not verified (not needed for v1).
- 2026 holiday list cross-checked from secondary sources (NSE table did not load). 15 Jan 2026 is in the list from one source only; it is in the past and needs no action.


## Session 23 Nov 2026 (overnight build, live test pending)
- Live-check script: scripts/live_check.py (backend, token, Upstox acceptance, feed, quotes, alerts). Run before 09:15 and after 15:30.
- Feed gap report: scripts/feed_gap_report.py (in-session only).
- Recording replay: determinism passes on all three recordings. FAIL is the known crossed-book finding: 19 Nov has crossed books from 09:00 to 15:29 (6,251 quotes); 20 Nov from 09:00 to 09:09 (5,202); 18 Nov from 15:20 to 15:28. Sampled 19 Nov crossings have exchange times 15:58-15:59 IST with bid far above ask (e.g. 305 vs 287). Not yet root-caused; the matching guard refuses these quotes, so no fills came from them.
- Quotes: change from Upstox net_change (change from yesterday's close). prev_close = last_price - net_change. NOT ohlc.close: that is the current candle's close, equal to LTP intraday, which made change show 0 on 23 Nov. Returns null when inputs are missing; never substituted.
- UI: screenshot-style layout (Watchlist home with three tabs, Orders, Positions, Session); tap a row for the order sheet; CTA names the side.
- Not verified on device: the app was built after the phone disconnected; install pending.

## Recorder and session capture (23 Nov 2026, added)
- The feed runner now records every raw frame to data/recordings/<UTC stamp>.jsonl. Each token paste starts a new file; a backend restart stops recording until a token is pasted.
- Recording is flushed per frame, so a live reader sees every frame written. /feed/status reports the file name and frame count.
- Backend output is kept in data/backend_api.log (the uvicorn process writes there).
- Scripts: scripts/recorder_check.py (completeness, parse errors, in-session gaps, long silences with times, session-window book quality); scripts/feed_gap_report.py (heartbeat data); scripts/live_check.py (backend, token, Upstox, feed, quotes, alerts); scripts/replay_check.py (determinism).

## Measured on existing recordings (23 Nov 2026)
- 20 Nov 2026: 3-hour silence inside the session, Fri 09:47-12:57 IST. Not explained by the file alone; the new recorder check reports it. Cause unknown: feed or recorder.
- 19 Nov 2026: crossed quotes across 09:00-15:29 (6,251). Not root-caused.
- 18 Nov 2026: crossed book 15:20-15:28; longest in-session silence 282 s, starting at 15:15.
- Determinism (replay) passes on all three files.

## Live test status for 23 Nov (today)
- Not run yet at time of writing. Token must be pasted on the phone (Session tab) after each backend restart.
- The first live session should produce a recording; run scripts/recorder_check.py on it and read the long-silence and book-quality lines.
- Test order (LIMIT buy well below price, then cancel) verified through the backend on 23 Nov: placed, PENDING, cancelled, cash restored. The test trade record stays in the Momentum portfolio.

## Heartbeat
- Still 10 s in code (FEED_MAX_AGE_MS). Measured in-session p99.9 is 0.7-3 s on the data that has no long silences. The 3-hour silence on 20 Nov is unexplained; a heartbeat cannot tell a quiet stock from a dead feed without a per-frame heartbeat, so the 10 s rule is kept until live data is measured.

## Next-session exits (23 Nov 2026, built, NOT yet running in the live process)
- A daily-close breach used to record a scheduled exit and sell nothing. Now: backend/app/engine/next_session.py places a LIMIT sell at the scheduled price at the next open, and converts the unfilled remainder to MARKET after 15 minutes (spec). Each action is an append-only trigger row (NEXT_SESSION_PLACED / NEXT_SESSION_CONVERTED); a repeat call places nothing.
- backend/app/engine/next_session_loop.py runs it every 30 s, only on trading days, only from the open to open+30 min. Wired into the API lifespan.
- Tests: tests/test_next_session.py (8 + 2 loop/holiday tests). Mutation check: removing the open-time guard makes the test fail.
- NOT yet live: the running backend (started before this change) does not have the loop. It loads at the next backend restart. Restarting clears the token, so it was not restarted during the 23 Nov session. First effective run: the next restart before a trading open.

## Recorder check on live day
- scripts/session_watch.py logs feed open/stale/close and recording frames to data/session_watch_<date>.log.

## Holiday fact
- 24 Nov 2026 (Tue) is a market holiday. Next trading day after 23 Nov is 25 Nov 2026.

## 23 Nov 2026, live session (09:15 open)
- 09:15:01 feed LIVE (watcher). Recording file 20261123T030749Z.jsonl; 288 frames in first 15 min; 0 parse errors; in-session silence max 0.5 s; NO crossed or one-sided books in the first 15 min.
- live_check PASS at 09:15 and 09:20; backend log: 0 errors.
- BUG FOUND 09:20: watchlist change always 0.00 because ohlc.close == LTP intraday. FIXED in code (uses net_change; regression test added), 249+ tests pass. NOT live until the backend restarts (restart drops the feed and needs a token paste, so it was deferred to after the session).
- The session is still open at time of writing; re-check the recording at 15:30 with recorder_check.py.

## 23 Nov 2026 - first live feed outage (09:52)
- 09:52:31 IST: worker heartbeat timeout (10 s silence); reconnect #1 after 1 s; connection attempt 2 succeeded; feed live again 09:52:44. Outage about 12 s by the watcher (FEED STALE at 09:52:34).
- Verified: zero executions written in the outage window (freshness gate held; no fills on stale data).
- Verified: recorder captured the gap. recorder_check reports max in-session silence 21.3 s (outage + reconnect) as WARN.
- Heartbeat 10 s fired correctly for a 12 s outage. One outage is not enough to change the threshold; re-measure at close.
- Cause of the feed silence: not identified from logs (no server error; upstream stall). Track recurrence.

## 23 Nov 2026 - UI and order-type decisions (planned, NOT built)
- Watchlist change and % change: hide the value when unavailable; never show 0.00 as a fallback.
- Stocks reorderable by drag (Momentum, Value, Swing).
- Pending orders editable (order type, qty, price); cancel-and-replace is the fallback.
- Order entry shows validity (DAY or GTC).
- Single order list with a portfolio tag, not a portfolio dropdown.
- Order entry defaults to the portfolio of the active watchlist (Value opens Value).
- Feed subscription: subscribe every watchlist and open-order symbol, not only config/watchlist.txt. Needs a backend restart. Blocks INDHOTEL and ABFRL fills.
- TRIGGER BUY (decided 23 Nov, Paresh): trigger basis is LTP. Stored as WAITING_TRIGGER with no cash reserved. Activates when LTP >= trigger, then becomes a LIMIT BUY through the existing matcher.
- Limit below trigger for BUY: rejected. The UI disables the button in that case (Dhan behaviour). Limit equal to or above trigger: allowed.
- Validity applies (DAY or GTC). A DAY trigger still waiting at 15:30 is cancelled.
- Build after the restart. Needs tests before going live.

## 23 Nov 2026 - ABFRL order note
- ABFRL GTC BUY 1000 at limit 38 was intended as a test. Market was about 37.8, so it should have filled once subscribed. It did not fill because ABFRL was not subscribed. Not a matching failure.

## 23 Nov 2026 - second feed outage, 15:15, and reconnect bug
- 15:15:27-15:16:12: six heartbeat timeouts. Frames show the feed sent nothing on those sockets (about 2 frames each, then silence). Not a parser or recorder fault.
- Cause in our code: the reconnect backoff reset to 1 s on every successful connect, including sockets that never delivered a frame, so reconnects ran every ~11 s instead of growing. FIXED in worker.py: backoff grows on silent connections and resets only after a frame arrives. Regression tests: tests/test_feed_backoff.py (2 tests; mutation check confirms the silent-socket test fails under the old behaviour). Suite 252 passing.
- NOT LIVE YET: the running backend still has the old worker. Restart after the close (it clears the token; paste again before 25 Nov open).
- Upstream cause of the silence itself is still unknown; monitor recurrence.

## 23 Nov 2026 - END OF LIVE SESSION
- Feed: live 09:15:01; closed 15:30:00 (session_closed). Recording 20261123T030749Z.jsonl: 126,220 frames, 0 parse errors.
- Outages: 09:52 (12 s, heartbeat; no fills in window). 15:15-15:29: repeated dead sockets, each ~11 s, about 6+ heartbeat timeouts plus one at 15:29:52. Recovered each time. Cause upstream or unknown.
- 15:30 cutoff ran (expired=0): no DAY order was live to test expiry. NOT verified: DAY expiry of a live order.
- Book quality: 1,740 crossed quotes, all 15:20-15:29 (guard refuses). First live-day evidence of the known crossed-book window. Root cause still open.
- Receive-time order: 9 backwards steps, all in a burst at 11:50:28-29 (frames stamped out of order). Not explained. Not a clock jump. Open.
- Watchlist change bug (ohlc.close == LTP) fixed and tested, live after restart.
- Worker reconnect backoff bug fixed and tested, live after restart.
- Next-session exit loop live after restart (no breach to act on).
- Backend restarted 15:32 with all fixes. The token was cleared and must be pasted on the phone before 25 Nov open (24 Nov is a holiday).
- Still NOT verified: quote-to-stop wiring on live LTP; 16:30 EOD job and finality; freshness refusal on a real stale window (the 09:52 and 15:15 gaps did not produce fills, but no explicit refusal event was observed).

## 23 Nov 2026 - close-out (session ended, items closed or changed)
- Recorder check (full day, 126,220 frames, 0 parse errors): WARN. Max in-session silence 21.3 s (09:52 outage); p99.9 1.01 s; data-derived minimum 3 s; configured heartbeat 10 s kept. Crossed books 1,740 in 15:20-15:29 window; guard refused them; root cause still open.
- Heartbeat finalised at 10 s: two outages (09:52 about 12 s, 15:15 window) were caught and the freshness gate held. No change to threshold.
- Live-day items 1-7: 1 gating PASS (09:15 open). 2 heartbeat FINAL 10 s. 3 freshness PASS (no false refusals in-session). 4 15:30 cutoff: NOT VERIFIED (backend restarted 15:32; no live DAY order existed). 5 EOD finality: NOT DONE (16:30 skipped, no token; no run for 23 Nov yet). 6 quote-to-stop on live LTP: NOT VERIFIED (no stop triggered). 7 marks: PASS (readout from live quotes).
- Open orders at 15:17: INDHOTEL GTC BUY 100 @ 910.5 and ABFRL GTC BUY 1000 @ 38, both PENDING. Cause of no fills: feed did not subscribe these symbols. Fixed in code (see below), not yet verified on a live tick.
- Code changes (NOT yet live-tested on the feed; backend restarted 17:58 with them):
  - PATCH /orders/{id}: edit an unfilled PENDING LIMIT order (qty, limit, validity). Cash re-checked excluding the order's own reservation. Refused if any fill or not PENDING. Audited (ORDER_EDITED). Tests: tests/test_order_edit.py.
  - GET /orders/{id} now returns validity.
  - Feed subscriptions: watchlist keys + every instrument with an active order are subscribed at token paste. Tests: tests/test_subscribe_keys.py.
  - Backend: 263 tests pass.
- Flutter (analyze clean, 7 client tests pass, NOT installed on phone):
  - Watchlist: change and % change hidden when missing (never 0).
  - Order sheet: opens on the portfolio of the watchlist it was tapped from; DAY/GTC picker.
  - Orders: one list across all portfolios, each order tagged with portfolio name and validity; no dropdown; Edit on unfilled pending LIMIT orders.
- Still NOT built: trigger BUY order (design approved: LTP basis; limit below trigger rejected; limit >= trigger allowed; WAITING_TRIGGER with no cash reserved; DAY cancelled at 15:30). Drag-reorder of watchlist stocks (needs persisted order; not built).
- Open: 23 Nov EOD close not collected. Option: paste token then run the EOD collector manually for 23 Nov (needs a small endpoint or script with the token in memory). Pending user go.
- Open: zero-byte recording files are still created at each token paste / restart (17:54 batch). Cause not found. Harmless, but clutters data/recordings.
- Open: 9 out-of-order receive times at 11:50 IST; cause not explained.
- Phone: not connected at close. APK with the Flutter changes is NOT installed yet; install with adb install -r after reconnecting (secure storage survives install -r).
