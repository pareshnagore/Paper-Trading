# Paper-trading app: status

Updated 25 Nov 2026 (IST). Source of truth for the project. Older notes are in
STATUS.bak-2026-11-23.md and STATUS.bak-2026-11-24.md; do not work from them.

## Read first
- Next trading day: Tue 25 Nov 2026 (today). Live checks below need a trading day.
- Backend: 267 tests pass. Flutter: 13 tests pass. `flutter analyze` clean.
- The Upstox token is cleared on every backend restart. Paste it on the phone's Session tab before trading.
- Start the backend from `backend/` (uvicorn app.api:app on 0.0.0.0:8000). Run tests from `backend/`.
- Phone: SM-E346B, device id RZCW915GE2D. Install with `adb install -r`. Build the app with
  `--dart-define=LEAP_API=http://100.74.120.51:8000` (Tailscale address).
- Backend restarted 25 Nov with the sell-leg code. Log: data\backend_api.log.

## Done

### Sell legs (built 25 Nov 2026)
- Every sell is a real order with its own id. Buys stay as before.
- Free shares for a new sell = position - remaining quantity of all active sells. A stop-loss sell
  reserves its quantity like any other sell.
- A new sell never changes an existing sell. Only the user does, by edit or cancel.
- One active stop-loss sell per trade (index uq_one_active_sl). Any number of limit or market sells
  within the free shares.
- Stop before the buy fills: a pending stop (not an order). When the first buy fill lands, it becomes
  a stop-loss sell sized to the filled shares.
- Stop rules: instant (LTP at or below trigger), 15-minute close, EOD close.
  EOD breach is recorded on the order; at the next open a DAY limit 1% below the trigger is placed
  (replaces the stop), and it converts to market after 15 min if unfilled.
- A fired stop-loss becomes a market sell and keeps retrying on each usable book until it fills
  or is cancelled. Before this build, a fired stop with no book was never retried.
- Exit All Now: cancels every active sell on the trade and places one market sell for the whole
  position, in one transaction. Refused (nothing cancelled) when there is no usable book.
- Edit an unfilled sell: quantity, type (Limit, Market, Stop-loss), trigger, rule, validity.
  Partly filled: quantity only, not below the filled amount. A fired stop cannot be edited.
- Cancel a waiting or pending sell: the free shares come back. A cancelled stop is not restored
  automatically; the position shows as unprotected in alerts.
- Migration: the live database was migrated 25 Nov (backup taken first). Existing stop rules are
  kept as read-only history. The one live stop (INDHOTEL, instant 900) is a pending stop.

### Flutter app (built 25 Nov 2026, not yet run against live data)
- Exit button on a position opens the sell ticket: Limit, Market or Stop-loss; quantity up to the
  free shares; Exit All Now behind its own confirmation.
- Orders: sells in Open open the same ticket to edit. Stop-loss cards show the rule and trigger.

### Earlier, verified on the live feed (23 Nov 2026)
- Feed gating at the 09:15 open and the 15:30 close.
- Watchlist quotes; change and % change from Upstox `net_change`, hidden when missing.
- Live-day token paste and feed start. Recording of every raw frame.
- Heartbeat at 10 s, validated by two real outages (09:52 and 15:15). No fills during either.
- Freshness gate held; no false refusals in session.
- Test order placed, left PENDING, cancelled; cash restored.

### Built, tested in unit tests, not yet run against live ticks
- BUY trigger orders: WAITING_TRIGGER, LTP activation, cash check at activation, limit at or above
  trigger, DAY expiry at 15:30.
- Buy order edit: qty, limit, validity (PATCH /orders/{id}).
- Feed subscriptions for watchlist, open orders, waiting sells and pending stops (INDHOTEL and ABFRL
  non-fill fix).
- Watchlist reorder, Portfolios summary, Orders list with symbol and portfolio.
- Reconnect backoff fix in the feed worker.

## Pending: build next (in order)
1. **Buy order edit: side, type, trigger.** Not built. Buy edits still cover qty, limit and validity
   only. Cancel-and-replace inside one atomic block needs a ledger transaction refactor first.
2. **Trailing stop (new stop kind).** Research (24 Nov): Dhan offers trailing SL with a trail jump;
   Upstox GTT has a STOPLOSS leg with `trailing_gap`. Proposed TRAILING_GAP: follows the high-water
   mark of LTP by a fixed gap, moves up only. Needs a stored high-water mark, a version per move,
   and tests. Not built.
3. **Analytics, Journal, Alerts screens.** Deferred (low priority). The backend alerts endpoint is
   built (no-book exits, EOD pending, unfilled remainders, unprotected positions); the app has no
   alerts screen yet.
4. **Market buy.** Deferred past v1. Needs a reference ask for the cash check.

## Pending: live-day verification (needs a trading day)
1. Subscriptions: INDHOTEL and ABFRL subscribed and ticking. Both GTC buys should fill when the ask is
   at or below the limit (INDHOTEL 910.5; ABFRL 38, a test order).
2. Trigger BUY with a trigger above price (waits), and the greyed-button case in the app.
3. 15:30 cutoff: a DAY trigger or DAY order is cancelled; GTC stays.
4. Instant stop fires on a real tick, then fills against the bid book. Check that a fired stop
   with no book stays PENDING and retries.
5. Exit All Now against a live bid book (cancels the stop, sells the position).
6. Partial sell: reduce a stop, place a limit for the freed shares.
7. 15-min close stop on a completed candle.
8. 16:30 EOD job: finality of the official close after 15:30. Not verified.
9. Freshness refusal: an explicit refusal event on a real stale window was not observed.

## Known gaps
- A buy that fills in several parts arms the stop-loss on the first fill only. Later fills are
  unprotected until the stop is edited. The alert shows the position as unprotected when no stop is
  active; a partly covered position is not flagged yet.
- A daily-close next-open limit is a DAY order. If unfilled at 15:30 it expires, leaving the position
  unprotected until the user acts.
- Market buys are refused at POST /orders: no reference ask.
- The last-book cache is in memory. A backend restart empties it, so the first exit after a restart
  is refused until a fresh usable book arrives.
- Alerts are API-only; the app has no alerts screen yet.

## Pending: operations
- Upstox token: pasted daily; held in backend memory only. Restart clears it.
- EOD scheduler runs inside the API. A restart on the day skips the 16:30 run; use POST /eod/run/{date}.
- 23 Nov EOD: collected manually at 18:24 (18 of 18 instruments). Finality unverified.
- Holiday calendar for 2027 due end of December 2026. Worker and EOD fail closed from 1 Jan 2027.
- Zero-byte recording files appear at each token paste or restart. Harmless.

## Open investigations (root cause unknown)
- Crossed books: 1,740 on 23 Nov (all 15:20 to 15:29), 6,251 on 19 Nov, and others on 18 and 20 Nov.
  The matcher's guard refuses them, so no fills came from them. Check first on the next live day.
- Feed silence: 20 Nov 3-hour silence (09:47 to 12:57 IST), cause unknown. 23 Nov outages at 09:52
  and 15:15 to 15:29. Upstream or unknown.
- Nine receive-time steps backwards at 11:50 on 23 Nov. Not explained.

## Locked decisions
- No real orders. Live order placement is a separate, explicitly approved build (not started).
- Three portfolios: Momentum, Value, Swing. Volume Scans deferred.
- Charges excluded; all results gross.
- Market hours 09:15 to 15:30 IST, continuous trading only. No auction logic.
- DAY orders cancelled at 15:30; GTC kept.
- Sells: every sell is an order with its own id. Free shares rule as above. Never changed by a new sell.
- One active stop-loss sell per trade. Limit and market sells alongside it within the free shares.
- Stop-loss rules: instant, 15-minute close, EOD close. A fired stop keeps retrying until it fills.
- EOD breach: next-open DAY limit 1% below the trigger, market after 15 min if unfilled.
- Official close from the EOD store for the EOD stop. Missing close = PENDING, never a substitute.
- Marks: last traded price of fresh current-session quotes. Stale or missing marks leave a position
  unvalued, never valued at cost.
- Exits and stops: market sells walk the bid book from the best bid down. No book = no order.
- The first stop on a position must sit below average cost. Later moves may go above cost.
- Sizing: 1% of equity risk per trade by default, floored, capped by free cash. Manual quantity allowed.
- Open-risk warning at 5% of equity; warnings never block orders in v1.
- Trigger BUY: basis is LTP; limit at or above trigger; below trigger is rejected (app greys the button).
- Stop-loss rows in `stop_rules` are read-only history from before 25 Nov 2026.

## Out of scope
- Closing auction and pre-open mechanics.
- eod_stability.py (KeyError on 20 Nov). Not used by the 16:30 job.
- Historical-endpoint comparison at 16:30.

## Locations
- Project root: D:\Hermes\leap (not a git repo).
- Backend: backend/app (api.py, engine, store, feed, eod). Sell legs: backend/app/store/sell_legs.py.
  Tests: backend/tests (test_sell_legs.py, test_sell_api.py for the new rules).
- App: leap_ui/lib. Client API: leap_ui/lib/api.dart. Sell ticket: leap_ui/lib/exit_ticket.dart.
- Scripts: scripts/ (live_check.py, recorder_check.py, feed_gap_report.py, session_watch.py).
- Data: data/paper.db (trades), data/eod.db (official closes), data/recordings (feed frames),
  data/backup (database backups taken before migrations).
- Reference: docs/MarketDataFeed_v3.proto, docs/feed_findings.md, docs/progress.md.
