# Paper-trading app ("Sulfur"): status

Updated 27 Nov 2026, 08:30 IST. Source of truth for the project. Older notes are in
STATUS.bak-2026-11-23.md and STATUS.bak-2026-11-24.md; do not work from them.

## Read first
- Today is Thu 26 Nov 2026. Live market checks need a trading day; the next session opens 09:15.
- Upstox token: paste on the phone's Session tab each day. It is held in backend memory only, and any
  backend restart clears it. The token was accepted at 07:36 today.
- Backend tests: 290 pass. Flutter tests: 14 pass. `flutter analyze` clean.
- App name is "Sulfur". The package id is still `in.paresh.leap_ui`, so installs update in place.
- Phone: SM-E346B, device id RZCW915GE2D. Install with `adb install -r`.
- Build Flutter from PowerShell, not bash (see Build notes).
- Start the backend from `backend/` with `..\.venv\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port 8000`.
  Log: data\backend_api.log. Run tests from `backend/`.

## Done

### Positions: Open and Closed tabs (27 Nov 2026)
- Open tab (default): open positions by portfolio, as before, with Exit on each card.
- Closed tab: closed trades across all portfolios, newest exit first. Each card shows exit date, portfolio, exit method (Stop hit or Manual exit), holding period and realised P&L (gross).
- `GET /trades` adds status, symbol, realised P&L, opened and closed times, and exit method (STOP if a stop-loss sell fired, else MANUAL).
- Installed on SM-E346B. The phone reaches the backend. Visual check on the phone still to do.

### Buy order edits and market buy (27 Nov 2026)
- Buy edit: a LIMIT buy can become a TRIGGER buy and back, and a trigger's price can change.
  Side and portfolio stay fixed. Edits run under one transaction with the cash check, so the check
  and the write are atomic (the old separate check is removed).
- A LIMIT buy reserves cash; a TRIGGER waits and reserves none. Switching between them releases or
  reserves cash in the same step. Omitting `kind` keeps the order's current type.
- Refused: a limit below the trigger, a filled buy, a buy that is not PENDING or WAITING_TRIGGER.
- Market buy: matched once against the last fresh ask book. Refused (nothing stored) when the feed is
  stale (FEED_STALE), there is no usable book, or free cash cannot cover the fills the book would give.
  Any unfilled remainder is cancelled (reason UNFILLED_REMAINDER_CANCELLED). Protection is set after
  the fill, as for limit buys. Cash check, insert and match run under one lock.
- Tests: 15 new backend tests (test_buy_edit_and_pnl.py) and 6 market-buy tests (test_sell_api.py).
  Flutter: edit sends kind and trigger; Market buy reports fills and cancelled remainder.
- Live server: a market buy with no feed is refused with FEED_STALE (verified). A live fill is not yet
  verified (needs the token and feed at 09:15).

### P&L and trade status fixed (27 Nov 2026)
- Cause: nothing wrote trades.status, closed_at_ms or realized_gross. Every trade stayed PENDING with
  realised 0, so the summary showed 0 realised P&L and trades with closed positions looked open.
- Fix: the trade row is rewritten from executions after every fill (store.sync_trade). Position cost
  uses the moving-average method (the old code averaged all buys, wrong after a re-entry).
- One-time repair at startup (schema_meta flag trade_status_synced). Backup taken first:
  data/backup/paper-before-pnl-fix-20261127-074512.db. Verified on the live copy: INDHOTEL is CLOSED
  with realised -215.45 (the earlier "about 210" was an estimate; the DB figure is exact).
- Momentum now shows realised -295.45, equity reconciles to cash, unrealised is 0 with no positions.

### Fill bug fixed (25 Nov 2026)
- Symptom: INDHOTEL BUY 100 @ 903 stayed PENDING all day, with a live book and an open feed.
- Cause: migration `_migrate_order_triggers` renamed `orders` to `orders_old` and dropped it. SQLite
  rewrote the foreign keys of `executions` and `processed_snapshots` to point at `orders_old`. Every
  fill then failed with "no such table: main.orders_old". The matcher logged the exception and
  carried on, so nothing showed on screen.
- Fix: the migration rebuilds `orders` as `orders_new`, copies, drops, then renames into place. Foreign
  keys are off for the rebuild, as SQLite requires.
- Live repair: `executions` and `processed_snapshots` rebuilt to reference `orders`. Backup:
  `data/backup/paper-live-before-fkrepair-20261125-130515.db`. Integrity ok, FK check clean.
- Regression tests: `tests/test_fill_after_migration.py` (2 tests). Both failed before the fix.
- Verified live: INDHOTEL BUY filled 100 of 100 at 13:05 IST (14 @ 901.65, 49 @ 901.75, 37 @ 901.80).

### INDHOTEL stop fired (25 Nov 2026, live)
- The sell stop-loss armed at 13:05:17 (trigger 900, instant).
- At 13:12:29 LTP reached 899.70 and the stop fired. It sold 100 @ 899.60 against the bid book.
- Realised loss ≈ ₹210 gross, before charges. This is the first live stop test, and it behaved as designed.
- Bug, open: the trade `tr_e74c5593` still shows status PENDING, with no closed_at and realized_gross 0.
  Its open_qty is 0, so it's flat, but the status and P&L never updated. Positions and Portfolio views
  may treat it as open or show no P&L. Fix before relying on those screens.

### Sell legs (built 25 Nov 2026)
- Every sell is a real order with its own id. Buys stay as before.
- Free shares for a new sell = position minus remaining quantity of all active sells. A stop-loss sell
  reserves its quantity like any other sell.
- A new sell never changes an existing sell. Only the user does, by edit or cancel.
- One active stop-loss sell per trade (index uq_one_active_sl). Any number of limit or market sells
  within the free shares.
- Stop before the buy fills: a pending stop (not an order). On the first buy fill it becomes a
  stop-loss sell sized to the filled shares.
- Stop rules: instant (LTP at or below trigger), 15-minute close, EOD close.
  EOD breach is recorded on the order; at the next open a DAY limit 1% below the trigger is placed
  (replaces the stop), and it converts to market after 15 min if unfilled.
- A fired stop-loss becomes a market sell and keeps retrying on each usable book until it fills or
  is cancelled.
- Exit All Now: cancels every active sell on the trade and places one market sell for the whole
  position, in one transaction. Refused (nothing cancelled) when there is no usable book.
- Edit an unfilled sell: quantity, type (Limit, Market, Stop-loss), trigger, rule, validity. Partly
  filled: quantity only, not below the filled amount. A fired stop cannot be edited.
- Cancel a waiting or pending sell: the free shares come back. A cancelled stop is not restored
  automatically; the position shows as unprotected in alerts.
- Migration: live database migrated 25 Nov (backup first). Existing stop rules kept as read-only history.

### Flutter app
- Sell ticket (25 Nov): Exit opens it with Limit, Market or Stop-loss, quantity up to the free shares.
  Exit All Now sits behind its own confirmation. Orders edits sells on the same ticket. Stop-loss
  cards show the rule and trigger.
- Renamed to "Sulfur" (26 Nov): Android label and in-app title.
- Launcher icon regenerated at all five densities from `Screenshots/logo_candidate_v2.png`.
  - Caveat: the source is an opaque 3D render with a grey backdrop. Background removal was tried and
    damaged the pale glass, so the icon is a square tile. For a clean icon, supply a transparent PNG
    or the layered source.
  - Originals backed up in the cache scratch folder (res_backup_before_sulfur).
- Installed on the phone on 26 Nov (07:26 UTC). Package updated in place.

### Earlier, verified on the live feed (23 Nov 2026)
- Feed gating at the 09:15 open and the 15:30 close.
- Watchlist quotes; change and % change from Upstox `net_change`, hidden when missing.
- Live-day token paste and feed start. Recording of every raw frame.
- Heartbeat at 10 s, validated by two real outages (09:52 and 15:15). No fills during either.
- Freshness gate held; no false refusals in session.
- Test order placed, left PENDING, cancelled; cash restored.

### Built, unit-tested, not yet run against live ticks
- BUY trigger orders: WAITING_TRIGGER, LTP activation, cash check at activation, limit at or above
  trigger, DAY expiry at 15:30.
- Buy order edit: qty, limit, validity (PATCH /orders/{id}).
- Feed subscriptions for watchlist, open orders, waiting sells and pending stops.
- Watchlist reorder, Portfolios summary, Orders list with symbol and portfolio.
- Reconnect backoff fix in the feed worker.

## Current state (27 Nov 2026, 08:30 IST)
- Backend restarted on the new code at 08:22. No Upstox token was set at that point; paste it on the Session tab before 09:15.
- Phone: APK with the Positions Open/Closed tabs installed; the phone reaches the backend at 100.74.120.51:8000.
- Active orders: one only. HDFCLIFE BUY 100 TRIGGER 601, WAITING_TRIGGER (Swing).
- Closed trades: INDHOTEL (stop hit, -215.45) and ABCAPITAL (15-minute close stop, -80.00).
- The test orders from 26 Nov are gone from the DB (ABFRL BUY filled at 39.15, see below). Open positions: none.
- ABFRL: the buy filled 1000 at 39.14-39.15 (limit was 39.15, not 38 as an earlier note said). Sold flat
  through a market sell (38.69-38.70). Realised as recorded in the DB.

## Bugs
1. **Closed trade stays PENDING.** Fixed 27 Nov (see Done). Trade status and realised P&L are now written from executions.
2. **Matching failures are silent.** Closed 27 Nov (decided not to pursue; the owner will raise it again if it recurs).

## Pending: build (v2)
1. **Trailing stop, 1% trail.** Decided 28 Nov 2026. Stop follows the high-water mark at 1% below it,
   moves up only, each move stored as a new version. Not built.
2. **Volume Scans portfolio.** Deferred (decided earlier). Planned design: BTST and DAY orders, 5-slot cap.
   Not built.
3. **Ledger screen.** Planned with the profile menu. Not built.
4. **Charges model.** All P&L is gross in v1. A configurable charge model is to be added later.

## Accepted v1 gaps (agreed 28 Nov 2026; not scheduled for v2 unless you say so)
- Multi-fill buy arms the stop on the first fill only.
- DAY next-open limit expires unfilled at 15:30; position left unprotected.
- Last-book cache is in memory: first exit after a restart waits for a fresh book.

## Done (not open)
- Price rule, one source for Watchlist and Positions (28 Nov 2026). A price is shown when its trade is
  within 60 s: feed tick first, then REST quote (REST carries last_trade_time). Otherwise today's last
  trade is shown (the close after 15:30). A previous day's price is never shown; no price is blank.
  UI shows only the price. Source and status are returned by the API for debugging only.
  Code: backend/app/feed/prices.py; watchlist and readout both call it. Tests: tests/test_price_rule.py.
- Mid-session subscription: adding a watchlist symbol, a trade or an order subscribes it on the live feed
  at once (_subscribe_live). Before this, a new symbol waited for a backend restart.
- Protection shown on the Positions card (Stop). Order-edit sheet shows any pending stop. Decided, built.
- Navigation: bottom bar Watchlist, Orders, Positions, Portfolios; profile avatar opens Journal,
  Analytics, Alerts, Session. Built 28 Nov; not yet checked on the phone.

## Pending: live-day verification (next trading day, 09:15 open)
1. Feed live at 09:15. Watch that ABFRL (38) fills only if the ask reaches 38.
2. Trigger BUY with a trigger above price (waits), and the greyed-button case in the app.
3. 15:30 cutoff: a DAY order or trigger is cancelled; GTC stays.
4. Instant stop fires on a real tick and fills against the bid book, as INDHOTEL did. A fired stop with
   no book stays PENDING and retries.
5. Exit All Now against a live bid book.
6. Partial sell: reduce a stop, place a limit for the freed shares.
7. 15-minute close stop on a completed candle.
8. 16:30 EOD job: finality of the official close after 15:30. Not verified.
9. Freshness refusal on a real stale window: not yet observed.
10. Crossed-book quotes: check whether they recur, and confirm no fill comes from one.

## Known gaps (accepted for v1)
- A buy that fills in several parts arms the stop-loss on the first fill only. Later fills are
  unprotected until the stop is edited. A partly covered position is not flagged yet.
- A daily-close next-open limit is a DAY order. If unfilled at 15:30 it expires, leaving the position
  unprotected until the user acts.
- Market buy cash check uses the fills of the last book; a book that moves before the match can fill differently (the match runs against the same snapshot, so no gap in practice, but it is not a live-tick test yet).
- The last-book cache is in memory. A backend restart empties it, so the first exit after a restart is
  refused until a fresh usable book arrives.
- Alerts are API-only until the app screen is wired in.

## Open investigations
Closed 27 Nov 2026 by the owner's decision. Not to be worked on unless the owner reopens them.
- Crossed books (23 Nov and earlier). The matcher refuses them; no fills came from them.
- Feed silence (20 Nov, 23 Nov outages). Freshness gate held; no false fills.
- Upstox 401 loop (25 Nov). Cause not investigated further.
- Receive-time steps backwards (23 Nov). Not investigated further.

## Pending: operations
- Upstox token: pasted daily; held in backend memory only. Restart clears it.
- EOD scheduler runs inside the API. A restart on the day skips the 16:30 run; use POST /eod/run/{date}.
- 23 Nov EOD: collected manually at 18:24 (18 of 18 instruments). Finality unverified.
- 2027 holiday calendar: owner supplies it when available. Do not raise it again until then.
- Zero-byte recording files appear at each token paste or restart. Harmless.

## Build notes
- Backend tests: `..\.venv\Scripts\python.exe -m pytest -q` from `backend/`.
- Flutter analyze and tests: run from PowerShell. From bash, `flutter` fails with "Unable to find git":
  the Gradle step calls `where` through cmd, which the bash PATH does not reach.
- APK: PowerShell, `flutter build apk --debug --dart-define=LEAP_API=http://100.74.120.51:8000`, then
  `adb install -r build\app\outputs\flutter-apk\app-debug.apk`.
- Background jobs in bash lose PATH (no `tail`, `dirname`, `powershell.exe`). Run them in the foreground.

## Locked decisions
- No real orders. Live order placement is a separate, explicitly approved build (not started).
- Three portfolios: Momentum, Value, Swing. Volume Scans deferred.
- Charges excluded; all results gross.
- Market hours 09:15 to 15:30 IST, continuous trading only. No auction logic.
- DAY orders cancelled at 15:30; GTC kept.
- Sells: every sell is an order with its own id. Free-shares rule as above. Never changed by a new sell.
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
- Package id `in.paresh.leap_ui` stays (changing it would reset the install and its stored token).

## Out of scope
- Closing auction and pre-open mechanics.
- eod_stability.py (KeyError on 20 Nov). Not used by the 16:30 job.
- Historical-endpoint comparison at 16:30.

## Locations
- Project root: D:\Hermes\leap (not a git repo).
- Backend: backend/app (api.py, engine, store, feed, eod). Sell legs: backend/app/store/sell_legs.py.
  Schema migrations: backend/app/store/store.py (`_migrate_*`). Tests: backend/tests.
- App: leap_ui/lib. Client API: leap_ui/lib/api.dart. Sell ticket: leap_ui/lib/exit_ticket.dart.
  Android: leap_ui/android/app/src/main (AndroidManifest.xml label; res/mipmap-* icons).
- Scripts: scripts/ (live_check.py, recorder_check.py, feed_gap_report.py, session_watch.py).
- Data: data/paper.db (trades), data/eod.db (official closes), data/recordings (feed frames),
  data/backup (backups taken before migrations and repairs).
- Screenshots: Screenshots/ (Dhan and Upstox references; logo_candidate_v2.png is the app icon source).
- Reference: docs/MarketDataFeed_v3.proto, docs/feed_findings.md, docs/progress.md.
