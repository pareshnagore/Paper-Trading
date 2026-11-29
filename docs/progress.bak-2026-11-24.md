# Paper-trading progress log

One entry per Hermes conversation. Newest first. Each entry lists what was built, decided, and left open. Detailed status is in docs/STATUS.md.

---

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

## 24 Nov 2026 (session: exits, stops research, status cleanup)

**Built and tested**
- Manual position exit: POST /trades/{id}/exit sells the whole open position at market against the last usable bid book. Refuses with 409 when there is no position or no usable book. The book cache is filled only from books that pass the matcher's book guard (crossed or empty books are never cached). Tests: tests/test_manual_exit.py (4). Backend: 288 pass.
- Flutter: menu reordered (Watchlist, Orders, Positions, Portfolios, Session); funds-needed line on the order sheet; watchlist and portfolio screens confirmed on device.
- Backend restarted 24 Nov to load the portfolio summary and reorder endpoints; the Momentum summary returns 200.

**Researched (not built)**
- Dhan: trailing stop-loss with a trail jump; SL-Limit vs SL-Market; Super Orders with an optional TSL leg.
- Upstox: GTT STOPLOSS leg with `trailing_gap`; GTT TSL changes are returned on the portfolio stream.
- Decision: the next stop kind is TRAILING_GAP (high-water mark, moves up only). Not started.

**Not done**
- Position Exit and Stop edit UI in the app (backend exit exists; stop edit route exists).
- Order edit for side, type and trigger: needs a ledger transaction refactor first (cancel-and-replace must be atomic).
- Live verification of anything built since 23 Nov (see STATUS.md, live-day checklist).

**Docs**
- STATUS.md rewritten as a structured status file (done, pending, verification, decisions). The previous version is kept as STATUS.bak-2026-11-24.md (and STATUS.bak-2026-11-23.md).

**Next chat:** 25 Nov desktop session. Paste the token on the phone (Session tab) first. Then the live checks in STATUS.md, then build Exit and Stop-edit in the app.
