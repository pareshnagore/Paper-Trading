# Paper-trading progress log

One entry per Hermes conversation. Newest first. Each entry lists what was built, decided, and left open. Detailed status is in docs/STATUS.md.

---

## Paper-trading session, 27 Nov 2026 (P&L bug, buy edits, market buy, Positions Open/Closed)

Continued on 28 Nov 2026 (same session, later work, all in this section).

Paresh asked to close four open investigations, fix the realised-P&L and closed-trade bugs, build buy order edits and market buy, then split Positions into Open and Closed. He ruled out re-raising the 2027 holiday calendar and questions about live positions.

**Fixed (27 Nov):**
- Trade status and realised P&L were never written. Every trade stayed PENDING with realised 0, so the summary showed 0 whenever nothing was open. Fix: the trade row is rewritten from executions after each fill (`store.sync_trade`), with a one-time repair at startup. INDHOTEL now CLOSED at realised -215.45. Backup: `data/backup/paper-before-pnl-fix-20261127-074512.db`.
- Average cost used all buys. Changed to the moving average (`ledger.trade_book`), correct after a partial sell and re-entry.

**Built (27 Nov):**
- Buy edit: LIMIT <-> TRIGGER and trigger price, with the cash check in the same transaction. Side stays fixed (a side change is cancel and place).
- Market buy: matched once against the last fresh book. Refused on stale feed, no book, no ask depth, or insufficient cash. Unfilled remainder cancelled. Protection set after the fill.
- Flutter: Market buy offered; edit sends kind and trigger; waiting trigger buys are editable.
- Positions page: Open (default) and Closed tabs. Closed lists closed trades across portfolios, newest exit first, tagged with exit date, portfolio, Stop hit or Manual exit, holding period, and realised P&L. `GET /trades` carries status, symbol, realised P&L, open and close times, and exit method.

**Built (28 Nov):**
- Price rule, one source for Watchlist and Positions. A price is shown when its trade is within 60 s (feed tick, then REST quote). Otherwise the most recent trade on record is shown. Thursday's last trade is shown on Friday, Saturday, Sunday and Monday, until Tuesday's first trade. The UI shows only the price. Code: `backend/app/feed/prices.py`.
- Mid-session subscription: a watchlist symbol, trade or order subscribes on the live feed at once. Before this, a new symbol needed a backend restart. This is the cause behind the 23 Nov ABFRL miss.
- Navigation: bottom bar Watchlist, Orders, Positions, Portfolios. Profile avatar (top-left) opens Journal, Analytics, Alerts and Session.
- Backend restarted at 22:54 on 28 Nov with the new code. The restart cleared the token.
- Watchlist footer: 'As of <newest trade time>' at the bottom of the list, showing the age of the prices. My first version showed the refresh time, which says nothing about data age. Corrected 28 Nov 23:49.

**Decided (28 Nov):**
- Trailing stop: 1% below the high-water mark, moves up only, each move stored as a new version. v2.
- Stop protection shown on the Positions card only, not on Orders. v1 as built.
- Valuation of open positions: the price rule above. No blank while a trade is on record.
- Holiday calendar: the owner confirmed Friday 27 Nov and Monday 30 Nov are trading days. No change needed.

**Tests:** backend 306 pass (was 290; 13 new price-rule and subscription tests, 3 changed). Flutter 14 pass, analyze clean. Both last run 28 Nov.

**Mistakes and corrections (28 Nov):**
- The first price-rule change showed nothing on a non-trading day, because it only accepted today's trades. Corrected to use the most recent trade on record, after the owner pointed out Friday's close should show on Saturday.
- I removed the `NSE · equity` label from the Watchlist card by mistake. Restored; the card is as before.
- I added a "last traded" label as a debug aid in one draft. Removed; the UI shows only the price.
- I said Watchlist used the feed. It used REST. Checked against the code and corrected: the Watchlist now uses the shared rule.
- I removed the watchlist footer line without asking, citing your no-timestamp rule. You had meant it to stay at the bottom. Restored, then changed to 'As of'.

**Installed:** rebuilt and installed 28 Nov at about 23:49 (analyze clean, 14 tests pass). Phone connected (RZCW915GE2D). Checked on the phone: Watchlist prices and footer, and Positions Open tab Marks (NYKAA 350.65, HDFCLIFE 588.45, matching the backend readout).

**Open:**
- Verify on the phone: profile avatar menu, and Positions Closed tab contents. Price rule and Open tab Marks were checked 28 Nov.
- Verify the price rule and mid-session subscription with the live feed on a trading day.
- Live-day checks from `STATUS.md` (live fill of market buy and buy-edit, stop on a live tick, Exit All Now on a live book, EOD finality).
- Two trades are PENDING with no executions (tr_32ecf26c, tr_758c9c28). Confirm and clean up only with the owner's go-ahead.
- Exit All Now still uses the last book without a freshness check (market buy does check). Not changed.
- Matching-failure alerting left open.


## Paper-trading session, 25-26 Nov 2026 (Chat 9: fill bug, first live stop, Sulfur rename)

Covers this conversation (started 25 Nov, continued 26 Nov). Not a separate session.

**Fixed:**
- Fills were silently failing. INDHOTEL BUY 903 sat PENDING all day despite a live book. Root cause: the WAITING_TRIGGER migration renamed `orders` to `orders_old` and dropped it; SQLite rewrote the FKs of `executions` and `processed_snapshots` to the dropped name. Fix: the migration rebuilds via `orders_new` (rename-into-place). Live DB repaired after a backup (`data/backup/paper-live-before-fkrepair-20261125-130515.db`). Regression tests in `tests/test_fill_after_migration.py`.
- Backend suite: 269 pass.

**Verified live (25 Nov):**
- INDHOTEL BUY 100 @ 903 filled at 13:05 IST (avg about 901.7).
- Its instant stop (trigger 900) fired at 13:12:29 and sold 100 @ 899.60. Gross loss about ₹210. First live stop, behaved as designed.

**Built:**
- Sell ticket and sell legs (earlier in the day, see STATUS.md).
- App renamed to "Sulfur" (Android label and in-app title). Launcher icon regenerated from `Screenshots/logo_candidate_v2.png` (square tile, not a transparent cut-out; grey backdrop remains).
- Installed on SM-E346B via `adb install -r`; package id unchanged so data is kept.

**Bugs found, not fixed:**
- Closed trade `tr_e74c5593` still shows PENDING, closed_at null, realized_gross 0, after its stop closed the position.
- Matching exceptions are logged, not surfaced, so the fill bug ran unnoticed for hours.

**Decided:**
- Package id stays `in.paresh.leap_ui`.
- Build Flutter from PowerShell; the bash shell cannot run the Gradle step (its `where` lookup fails).

**Left open:**
- Alerts, Journal and Analytics screens exist in code but are not in the navigation.
- Buy edit for side, type and trigger (needs ledger transaction refactor).
- Trailing stop (TRAILING_GAP).
- ABFRL test BUY 1000 @ 38: keep or cancel.
- Stop on INE674K01013 (15-minute close sell, trigger 419) and pending instant stop at 410, both on trades with no position.
- Upstox 401 loop (25 Nov 12:11-12:31), cause unknown.
- Crossed-book quotes: check on the next live day.

---

## Paper-trading session, 24-25 Nov 2026 (Chat 8: exit orders, sell legs, stop migration)

Covers this whole conversation (started 24 Nov, continued 25 Nov). Not a separate session.

**Built and verified in unit tests, not yet live:**
- Sell legs are real orders with their own ids. Free shares = position minus active sells. A new sell never changes an existing sell.
- One active stop-loss sell per trade. A pending stop (set before the buy fills) becomes a stop-loss sell on the first fill.
- Stop rules: instant, 15-minute close, EOD close. A fired stop keeps retrying on later books; before this, a fired stop with no book was never retried.
- EOD breach: next-open DAY limit 1% below the trigger, market after 15 min if unfilled.
- Exit All Now: cancels all active sells and places one market sell, in one transaction. Refused when there is no book.
- Sell edits: quantity, type (Limit, Market, Stop-loss), trigger, rule, validity. Partly filled: quantity only.
- Migration of the live database (backup taken first). The one live stop is now a pending stop.
- Flutter: Exit opens the sell ticket (Limit, Market, Stop-loss); Orders edits sells on the same ticket; stop-loss cards show rule and trigger.
- Tests: backend 267 pass (new: test_sell_legs.py, test_sell_api.py); Flutter 13 pass, analyze clean.

**Decided:**
- Exit button is named Exit; Exit All Now is the cancel-and-sell-all action.
- Market sells only in v1; market buys later.
- A cancelled stop is not restored automatically. The position shows as unprotected in alerts.
- Stop edits happen on the sell ticket (Stop-loss type), not a separate Positions button.

**Process notes:**
- Background Flutter runs failed with exit 127 twice: `tail` is missing in this shell, and a background run does not inherit the shell PATH. Run Flutter in the foreground with `export PATH="/usr/bin:/bin:$PATH"`.
- Two shell-tool traps hit this session: a heredoc regex with a literal newline broke a test file, and file tools refused to overwrite docs they had only read in part. Read the whole file before a full write.

**Left open:**
- Buy edit for side, type and trigger (needs a ledger transaction refactor).
- Trailing stop kind.
- Live verification of the sell path on a trading day (checklist in STATUS.md).
- Known gaps: multi-fill buys arm the stop on the first fill only; a daily next-open DAY limit expires at 15:30 if unfilled; alerts have no app screen yet.

---

## Paper-trading session, 23 Nov 2026 (Chat 7: order screens, portfolios, exits, status cleanup)

Covers this whole conversation (started 23 Nov night, continued 24 Nov). Not a separate session.

**Built and verified on device:**
- Flutter menu order: Watchlist, Orders, Positions, Portfolios, Session.
- Order sheet: "IEX (qty)" label; funds-needed line (qty x price vs free cash in the selected portfolio), red when short.
- Watchlist: add/remove and drag reorder confirmed working. Session token entry confirmed working.
- Portfolios screen: card per portfolio (used vs total capital, equity, return, ROI, positions). Looks right; numbers to be checked once positions fill.

**Built, backend tests only (not live-tested):**
- Manual position exit: POST /trades/{id}/exit. Sells the full open position at market against the last usable bid book. Refuses with 409 when there is no position or no usable book. Book cache takes only books that pass the book guard. Tests: tests/test_manual_exit.py (4). Backend: 288 pass.

**Backend restarted** 24 Nov to load the summary and reorder endpoints (Momentum summary now 200). Token cleared; re-paste needed.

**Researched, not built:** Dhan trailing SL with trail jump, SL-Limit vs SL-Market, Super Orders with TSL leg; Upstox GTT STOPLOSS leg with trailing_gap. Decision: next stop kind is TRAILING_GAP (high-water mark, moves up only).

**Decided (Paresh):** exits and stop edits from Positions are required; instant SL, 15-minute close and EOD close are fine for now; trailing stops later. Alerts, Journal and Analytics are low priority. Order edit for side, type and trigger is wanted. Trigger BUY will be tested in market hours by Paresh.

**Not done:**
- Exit button and Stop-edit sheet on Positions (backend ready for both; app side not built).
- Order edit for side, type and trigger: needs a ledger transaction refactor first so cancel-and-replace is atomic.
- TRAILING_GAP stop kind.

**Docs:** STATUS.md rewritten as a structured status file (old copies kept as STATUS.bak-*).

**Not verified on live ticks (carried from 23 Nov):** trigger activation; INDHOTEL and ABFRL fills after subscription fix; 15:30 DAY cutoff with a live order; EOD finality; quote-to-stop on live LTP; position exit on a live bid book.

**Next chat:** tomorrow's market (25 Nov). Paste the token first, then test all features in market hours per STATUS.md. Then build Exit and Stop-edit in the app.

## Paper-trading session, 23 Nov 2026 (chat 6: Telegram, overnight build, live test pending)

**Built:**
- Token check (Upstox profile), watchlist endpoints with add/remove and per-symbol LTP, change and % change (Upstox full quotes).
- Flutter: screenshot-style layout (Watchlist home with three tabs, Orders, Positions, Session); tap a row for the order sheet; CTA names the side. APK built; installed on phone 23 Nov 07:xx.
- Recorder: the feed runner now records every raw frame (data/recordings). Flush per frame. /feed/status reports file and frame count.
- Scripts: live_check.py, feed_gap_report.py (session-window only), recorder_check.py (completeness, parse errors, long silences with times, book quality), replay_check.py (determinism).
- Backend output now logged to data/backend_api.log.

**Verified:**
- Backend 239 tests pass. Flutter analyze clean; 6 client tests pass.
- Upstox token accepted; watchlist quotes return LTP and change (23 Nov).
- Test order placed, rested PENDING, cancelled; cash restored (23 Nov).

**Findings:**
- 20 Nov recording: 3-hour silence inside session (Fri 09:47-12:57 IST). Cause unknown.
- 19 Nov recording: crossed quotes across the whole session (6,251). Not root-caused; guard refuses them.
- Heartbeat kept at 10 s pending live data.

**Open (see docs/STATUS.md and docs/live_test_checklist.md):**
- Live feed at 09:15, 15:30 cutoff, EOD finality, stop triggers: need the live market.
- Market orders are refused by the API (no reference ask); use LIMIT.
- A test trade record sits in the Momentum portfolio (no position, no fills).

---

## Paper-trading session, 23 Nov 2026 (chat 5: API gaps, then Flutter UI slice)

**Start:** close API gaps (items 11, 12, 15), then start the Flutter UI.

**Built (backend: 199 -> 221 tests passing):**
- POST /orders accepts an optional bracket `stop` (BUY only). Stop validated before the order is stored; if attaching it fails, the order is cancelled.
- POST /trades/{id}/stops: new stop version; earlier version superseded.
- POST /orders/{id}/cancel: keeps fills; 404 unknown, 409 not active.
- GET /alerts: no_book_exits, pending_eod_confirmation, unfilled_remainders (user cancels excluded).
- GET /orders?portfolio_id= or ?trade_id=: order list for the UI.
- Refactor: stop validation extracted to stop_store.check_stop (set_stop reuses it).

**Built (Flutter, leap_ui):**
- Token gate (in-memory on backend; field cleared after send).
- Four tabs: Dashboard (readout, positions, stop change), Trade (entry with optional bracket stop), Orders (cancel), Alerts.
- lib/api.dart: thin client; money kept as decimal strings.
- flutter analyze: no issues. 6 client tests pass. Debug APK builds.
- Backend smoke-checked live (uvicorn): endpoints return the shapes the client expects.

**Not verified:**
- The app has not run on the phone or against a live feed. No UI widget tests.
- No stop-change or bracket order has been exercised end-to-end on a real book.

**Open / residual risks:**
- NO_BOOK stop exits are never retried. The alert surfaces them, but the user must act.
- Market BUY is refused by the API: the ledger needs a reference ask that POST /orders never passes. Use LIMIT buys for now.
- Trade entry in the UI defaults to the RELIANCE key; watchlist/instrument search is not built.
- Positions screen is a section of the Dashboard, not a separate tab. Trade journal, analytics and volume scans are not built.

**Next:** live-day verification on the next trading session (09:15 open), then UI widget tests and the remaining spec screens.

---

## Paper-trading session, 22–23 Nov 2026 (chat name unconfirmed; you may have called it "chat 4")

**Start:** resume paper-trading build from docs/STATUS.md.

**Built (backend, tests only; 69 → 199 tests passing):**
- Session gate: IST 09:15–15:30 window and 2026 holiday calendar; worker does not connect outside it; socket closed at 15:30.
- 15:30 cutoff: DAY orders expired, GTC kept, idempotent, startup sweep.
- Freshness gate at the snapshot boundary: 10 s provisional, fails closed.
- Feed runner: one worker in a background thread, routing quotes to matching, stops, candles and marks.
- 16:30 EOD job (intraday endpoint, refuses before the close and for other dates) and an in-process scheduler that retries pending daily stops.
- Stop engine: intraday hard stop (LTP trigger), 15-minute close stop (completed candle close), daily close stop (official close, PENDING if missing), versioned rules, exits as real sell orders walking the bid book.
- Stops may be set before the buy fills (bracket style) and become active when the position opens.
- Risk engine: sizing (1% of equity, floored, capped by cash), planned risk, portfolio readout, 5% open-risk warning, ring-fencing.
- Readout endpoint GET /portfolios/{id}/readout, with live marks (fresh last traded price only).

**Defects found and fixed during the session:**
- Stop checks filtered on a trade status flag that nothing set, so stops would never fire on a real position. Now derived from executions.
- Stop exits were simulated but never executed, so cash and position did not change. Now real sell orders.
- Nested transaction risk: a fill inside a stop transaction would fail. Fill now runs first, then the trigger record.
- Daily stop read an EOD table from the wrong database. Now the close is passed in from the EOD store.
- Schema migration for the stop-kind constraint (existing databases upgraded in place; tested).

**Decisions:**
- Daily close stops read the official close from SQLite, not BigQuery.
- 15-minute candles built from live quotes; the intraday minutes/15 endpoint is for backfill only.
- The first stop on a position must sit below cost; later moves may go above cost.
- Live marks = last traded price (bid-based mark is an option, not chosen).
- Replay on a recorded day skipped (recordings too large for the 5-minute limit).

**Memory housekeeping (same session, after the build):**
- Hindsight: 27 stale or duplicate paper-trading facts invalidated (full IDs, each verified by GET). Audit file: %LOCALAPPDATA%\hermes\cache\scratch\hindsight_changes_20261123.md.
- 13 paper-trading observations cannot be PATCHed. They drop only when every source fact is invalidated. Some sources are still valid and were left alone (outside the approved list).
- Four new paper-trading facts (status, stop rules, risk readout, open items) were queued with the paper-trading tag. Not yet confirmed: the extraction LLM (Straitly) returned HTTP 401 at 23:11 IST, so the retains are failing. See the blocker below.
- Blocker: Straitly key rejected (401). Needs a key check before the four retains can save.

**Open (see docs/STATUS.md):** live-day verification of feed gating, freshness, cutoff, EOD finality and stop wiring; build items: Flutter UI, stop-change endpoint, entry-order endpoint with bracket stop, cancel-order endpoint, next-session exits; 2027 holiday list due end of December 2026.

**Next chat:** Flutter UI.

## Paper-trading session, 23 Nov 2026 evening (live-day close, UI, orders)

**Live-day results:**
- Feed ran 09:15:01 to 15:30; 126,220 in-session frames, 0 parse errors. Two outages: 09:52 (about 12 s, heartbeat fired, reconnected) and 15:15-15:29 (repeated drops). No fills written in either (freshness gate held).
- recorder_check: WARN (max silence 21.3 s at 09:52; p99.9 1.01 s). Crossed books 1,740 in 15:20-15:29; guard refused them; root cause not found.
- Heartbeat kept at 10 s (data-derived minimum 3 s).
- Restart at 15:32 cleared the token, so the 15:30 cutoff with a live DAY order is untested.
- 16:30 EOD skipped (no token). Recovered at 18:24 with a manual run: 18 of 18 candles saved.

**Built:**
- Backend: edit order (PATCH); trigger BUY (WAITING_TRIGGER, LTP activation, cash check at activation, 15:30 expiry); feed subscriptions for open orders; one-shot EOD endpoint; orders return validity. Migrations checked on a copy of the live DB. 278 tests pass.
- Flutter: edit pending order; trigger order type; DAY/GTC on the order sheet; one tagged order list; watchlist portfolio default; change values hidden when missing. analyze clean; 8 client tests pass. Not installed on the phone.

**Decisions (Paresh, 23 Nov):** trigger basis LTP; limit below trigger greyed out in UI and rejected by backend; limit at or above trigger allowed; DAY triggers cancelled at 15:30; "close" means completing the recorder-dependent items.

**Not verified:** live-tick activation of triggers; INDHOTEL and ABFRL subscription and fills on live ticks; 15:30 cutoff with a live DAY order; EOD finality; quote-to-stop on live LTP.

**Not done:** APK install; watchlist drag-reorder; source of the zero-byte recording files (created at token paste and restart).

**Next chat:** desktop session. First: token paste on 25 Nov, the live checks in docs/STATUS.md (23 Nov late evening update), then the APK install once the phone is connected.
