# Paper-trading app ("Sulfur"): status

Updated 4 Dec 2026, 14:36 IST. Source of truth for the project. Older notes are in
STATUS.bak-*.md files; do not work from them.

## Read first
- **Live backend is the VM** (`vmi`, e2-micro): systemd unit `leap` (enabled, Restart=always), bound to
  `100.80.104.20:8000` (Tailscale only). Unit: /etc/systemd/system/leap.service. Committed code `a5c6846` (2 Dec). Since 4 Dec 14:27 the VM also runs the avg-fill backend change,
  copied from the PC working tree (not committed yet; see Done).
  `LEAP_TOKEN_FILE` points at algo's token file. Live data: `~/leap/data/paper.db`, `eod.db`,
  `config/watchlist.txt` (copied from PC 1 Dec 06:44, sha256 verified).
- **Algo's equity step (algo's project; changed on the VM 3 Dec 11:58 IST):** equity universe is the Nifty 500
  (495 names mapped to NSE_EQ), loaded in batches of 250. Saved list at `~/algo/data/reference/`. Original job kept
  as `~/algo/ingestion/minute_ohlc_job_v1.py`. Coverage on 3 Dec: 495 of 495 returned candles. Details: progress.md, 3 Dec.
- **PC backend is not used and not running.** One writer per database: the VM only.
- **Phone** (SM-E346B): APK built with `LEAP_API=http://100.80.104.20:8000`, installed 4 Dec 14:29 IST (includes
  the avg-fill change).
  Phone Tailscale must be on to reach the VM.
- **Upstox token:** read from algo's token file (`~/algo/auth/upstox_access_token.json`, refreshed by
  algo's 05:50 cron) by a watcher every 60 s. A Session-tab paste also works, but the file overwrites it
  within 60 s. Use one source only.
- **Memory logger:** `leap-memlog.timer` writes `~/leap/ops/memlog.csv` every 5 min (installed 1 Dec 07:21).
  Swap: `vm.swappiness` set to 10 on 4 Dec 2026, persisted in
  `/etc/sysctl.d/99-leap-swappiness.conf`. The 1 GB swapfile is kept as a spike buffer. Removal not decided;
  review after a week of memlog data.
- **Not verified yet:** recording cap at 3 GB under real load (check after 25 Dec).
- **Algo's crontab:** the `*/10` watchdog line (`sudo reboot` after two failed metadata checks) was removed on 4 Dec
  by the owner's decision. Backup: `~/crontab.bak-20261204-pre-watchdog` on the VM.
- Tests: backend 330 pass on the PC (4 Dec, incl. 7 avg-fill tests). On the VM only those 7 were run (4 Dec);
  the full VM suite is not re-run, per the owner.
- Flutter: 16 pass; `flutter analyze` clean (4 Dec).
- App name is "Sulfur". Package id `in.paresh.leap_ui` stays (installs update in place; a change would
  reset the stored token).
- Build Flutter from PowerShell, not bash (see Build notes).
- Local run, only if the VM is down: from `backend/`, `..\.venv314\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port 8000`.
  Log: data\backend_api.log. Run tests from `backend/`.

## Done (built and verified)

### VM checks (4 Dec 2026)
- Test-trade cleanup 4 Dec: 5 PENDING test trades with no executions deleted from `paper.db` (backup
  `data/backup/paper-before-test-trade-cleanup-20261204.db`). Left: 7 CLOSED, 1 OPEN (the 20-share test position, kept for testing).
- VM reboot test 4 Dec 13:08:47 IST (`shutdown -r`, owner's go-ahead). Back up 13:10:13 (about 90 s). `leap`,
  `upstox-webhook`, `tailscaled`, `cron`, `leap-memlog.timer` all active and enabled. Feed live (`feed_stale` false).
  Swappiness 10 persisted. Memory logger writing again. Reboot survival: verified.
- Algo equity 3 Dec: `portfolio-350213.market_data.minute_ohlc` has 709 instruments on 3 Dec (495 equity + 214 index)
  and 265,875 rows, equal to the batch counts in `minute_ohlc.log` (80,250 index + 185,625 equity). Duplicate check
  not run.
- `data/eod.db` `eod_bars` has 19, 18, 19 and 19 rows for 30 Nov, 1, 2 and 3 Dec (writer not checked).
- NYKAA DAILY_CLOSE stop (trade `tr_6647483e`): breached at 2 Dec EOD; NEXT_SESSION DAY limit 359.35 filled
  20 @ 361.90 on 3 Dec 09:15:13. Trade CLOSED, realised 162.90 gross.
- Trigger hook: 0 'trigger hook failed' lines in the leap journal on 3 Dec.
- Feed live on 4 Dec (checked): `feed_stale` false, `feed_age_ms` 967.

### Price rule: one source for Watchlist and Positions (28 Nov 2026)
- A price is shown when its trade is within 60 s: feed tick first, then the REST quote (REST carries
  `last_trade_time`). Otherwise the most recent trade on record is shown as the close.
- The most recent trade on record wins. On a non-trading day or during a feed outage this is the last
  trade of the last session. The holiday calendar is not used for this.
- No trade on record gives a blank price. The UI shows only the price: no status label and no time.
- The API returns `price_status`, `price_source` and `price_trade_ms` for debugging.
- Code: `backend/app/feed/prices.py`. Watchlist (`/watchlists/{name}/quotes`) and the portfolio readout
  (`/portfolios/{id}/readout`) both call it. Tests: `tests/test_price_rule.py`.
- Fixes the 28 Nov report of positions with no Mark (portfolio caption 'some positions have no fresh
  mark'). The Momentum and Swing readouts show no unvalued trades.
- Checked on the phone on Saturday 28 Nov, 23:36 to 23:49, with the feed off: Watchlist and Positions show
  the last trade on record, matching `/watchlists/{name}/quotes` and `/portfolios/{id}/readout`.
- Not yet checked with the live feed (see Open item 3).

### Mid-session subscription (28 Nov 2026)
- Adding a watchlist symbol, a trade or an order subscribes it on the live feed at once
  (`_subscribe_live`). Before this, a new symbol waited for a backend restart.
- Verified by tests only. Not yet checked with the live feed.

### Positions: Open and Closed tabs (27 Nov 2026)
- Open tab (default): open positions by portfolio, with Exit on each card. Stop shown on the card.
- Closed tab: closed trades across all portfolios, newest exit first. Each card shows exit date, portfolio,
  exit method (Stop hit or Manual exit), holding period and realised P&L (gross).
- `GET /trades` returns status, symbol, realised P&L, opened and closed times, and exit method (STOP if a
  stop-loss sell fired, else MANUAL).
- Installed on the phone 27 Nov. Visual check on the phone still to do.

### Navigation (28 Nov 2026)
- Bottom bar: Watchlist, Orders, Positions, Portfolios. Session moved out of the bar.
- Profile avatar (top-left) opens Journal, Analytics, Alerts and Session.
- Built and analyzed. Not yet checked on the phone.

### Buy order edits and market buy (27 Nov 2026)
- Buy edit: a LIMIT buy can become a TRIGGER buy and back, and a trigger's price can change. Side and
  portfolio stay fixed. Cash check and write run in one transaction.
- A LIMIT buy reserves cash; a TRIGGER waits and reserves none. Switching releases or reserves cash in the
  same step. Omitting `kind` keeps the order's current type.
- Refused: a limit below the trigger, a filled buy, a buy that is not PENDING or WAITING_TRIGGER.
- Market buy: matched once against the last fresh ask book. Refused (nothing stored) when the feed is stale
  (FEED_STALE), there is no usable book, or free cash cannot cover the fills. Any unfilled remainder is
  cancelled (UNFILLED_REMAINDER_CANCELLED). Protection is set after the fill.
- Tests: 15 backend tests in `test_buy_edit_and_pnl.py`, 6 market-buy tests in `test_sell_api.py`.
- Verified with the feed stopped: a market buy is refused with FEED_STALE. A live fill is not yet verified.

### P&L and trade status fixed (27 Nov 2026)
- Cause: nothing wrote trades.status, closed_at_ms or realized_gross. Every trade stayed PENDING with realised 0.
- Fix: the trade row is rewritten from executions after every fill (`store.sync_trade`). Position cost uses
  the moving-average method (the old code averaged all buys, wrong after a re-entry).
- One-time repair at startup (schema_meta flag `trade_status_synced`). Backup:
  `data/backup/paper-before-pnl-fix-20261127-074512.db`. INDHOTEL is CLOSED, realised -215.45 (DB figure).

### Fill bug fixed (25 Nov 2026)
- Cause: migration `_migrate_order_triggers` renamed `orders` to `orders_old` and dropped it. SQLite rewrote
  the foreign keys of `executions` and `processed_snapshots` to point at `orders_old`. Every fill failed with
  "no such table: main.orders_old". The matcher logged the exception and carried on, so nothing showed.
- Fix: the migration rebuilds `orders` as `orders_new`, copies, drops, then renames into place. Foreign keys
  are off for the rebuild, as SQLite requires.
- Live repair: `executions` and `processed_snapshots` rebuilt to reference `orders`. Backup:
  `data/backup/paper-live-before-fkrepair-20261125-130515.db`.
- Regression tests: `tests/test_fill_after_migration.py` (2 tests). Both failed before the fix.


### Sell legs (built 25 Nov 2026)
- Every sell is a real order with its own id. Buys stay as before.
- Free shares for a new sell = position minus remaining quantity of all active sells. A stop-loss sell
  reserves its quantity like any other sell.
- A new sell never changes an existing sell. Only the user does, by edit or cancel.
- One active stop-loss sell per trade (index uq_one_active_sl). Any number of limit or market sells within
  the free shares.
- Stop before the buy fills: a pending stop (not an order). On the first buy fill it becomes a stop-loss
  sell sized to the filled shares.
- Stop rules: instant (LTP at or below trigger), 15-minute close, EOD close. EOD breach is recorded on the
  order; at the next open a DAY limit 1% below the trigger replaces the stop, and converts to market after
  15 min if unfilled.
- A fired stop-loss becomes a market sell and keeps retrying on each usable book until it fills or is cancelled.
- Exit All Now (`POST /trades/{id}/exit-all`): cancels every active sell on the trade and places one market
  sell for the whole position, in one transaction. Refused (nothing cancelled) with no usable book.
- Edit an unfilled sell: quantity, type (Limit, Market, Stop-loss), trigger, rule, validity. Partly filled:
  quantity only, not below the filled amount. A fired stop cannot be edited.
- Cancel a waiting or pending sell: the free shares come back. A cancelled stop is not restored.
- Migration: live database migrated 25 Nov (backup first). Old stop rows kept as read-only history.

### Average fill price on the backend (4 Dec 2026, deployed 14:27)
- `avg_fill_price` on each order in `GET /orders` and `GET /orders/{id}`. Computed on read from `executions`
  (no new column). Quantity-weighted, `Decimal`, 2 decimals, ROUND_HALF_UP, string. Partial fills use the quantity
  filled so far. Null when nothing is filled.
- Code: `backend/app/api.py` (`_avg_fill_price`, list endpoint: one query for all fills in the list).
  Tests: `backend/tests/test_avg_fill_price.py` (7). Backend suite 330 pass on the PC.
- App: Orders page reads the field. The per-order detail loop and the app-side average are removed.
  Chip shows for filled and partly filled orders. `flutter analyze` clean; 16 tests pass.
- Deployed 4 Dec 14:27 IST: `api.py` on the VM (backup `~/api.py.pre-avgfill-20261204`), `leap` restarted (token loaded,
  feed live). Served check: all 9 orders carry `avg_fill_price`. APK installed on the phone at 14:29 (`adb install -r`).
- Phone (owner, 4 Dec): filled cards show the price. The price values were not checked; any bug will be raised separately.

### Flutter app
- Filled order cards show the average fill price in place of the status chip (1 Dec). Commit `54ffde9`.
  Superseded on 4 Dec by the backend field above.
- Sell ticket (25 Nov): Exit opens it with Limit, Market or Stop-loss, quantity up to the free shares.
  Exit All Now sits behind its own confirmation. Orders edits sells on the same ticket.
- Renamed to "Sulfur" (26 Nov): Android label and in-app title.
- Launcher icon regenerated from `Screenshots/logo_candidate_v2.png`. Caveat: the source is an opaque render
  with a grey backdrop, so the icon is a square tile.
- Watchlist card: symbol, `NSE · equity` subtitle, price, change. Unchanged except for the price source.
- Watchlist footer: 'As of <day date, time>' is the newest trade time among the list's prices, which is the
  age of the data. It is not the refresh time, and it is never shown under a card. Checked on the phone
  28 Nov 23:49 (shows 'As of Fri 27 Nov, 15:59').

### Verified on the live feed (23 Nov 2026)
- Feed gating at the 09:15 open and 15:30 close. Live-day token paste and feed start. Every raw frame recorded.
- Heartbeat at 10 s, validated by two real outages (09:52 and 15:15). No fills during either.
- Freshness gate held; no false refusals in session. Test order placed, left PENDING, cancelled; cash restored.

### Unit-tested, not yet run against live ticks
- BUY trigger orders: WAITING_TRIGGER, LTP activation, cash check at activation, limit at or above trigger,
  DAY expiry at 15:30.
- Reconnect backoff fix in the feed worker (grows on silent connections; resets only after a frame).

## Pending: build (v2)
1. **Trailing stop, 1% trail.** Decided 28 Nov 2026. Stop follows the high-water mark at 1% below it, moves
   up only, each move stored as a new version. Not built.
2. **Volume Scans portfolio.** Deferred. Planned: BTST and DAY orders, 5-slot cap. Not built.
3. **Ledger screen.** Planned with the profile menu. Not built.
4. **Charges model.** All P&L is gross in v1. Charges to be added later.
5. **Stop protection on the Positions card only.** Decided 28 Nov 2026: a stop set before entry is shown in the
   order-edit sheet, not on Orders. The pre-entry view in the edit sheet is to confirm.
6. **Migrating existing stop rows.** Undecided: convert each old stop to an SL order, or keep the old rows as
   legacy and apply the new model to new trades only.
7. **Alerts by push notification.** Alerts are API and in-app only. Not decided.

## Accepted v1 gaps (agreed; not scheduled)
- A buy that fills in parts arms the stop on the first fill only.
- A DAY next-open limit unfilled at 15:30 expires, leaving the position unprotected.
- The last-book cache is in memory: the first exit after a backend restart waits for a fresh book.
- Market-buy cash check uses the last book; a live fill is not yet verified.
- Alerts are API-only.
- Algo EOD equity: 679 instruments return no candles each run. Owner's decision (4 Dec): ignore, no filtering.

## Bugs
- None open. Earlier items are in Done.

## Open investigations
Closed by the owner (27 Nov and 4 Dec 2026). Not to be worked on unless the owner reopens them.
- Midnight memory spike, 2 to 3 Dec (about 320 MB process). Closed 4 Dec 2026, ignored by the owner. Owner's
  explanation (not verified): the 2 Dec minute job ran for hours on the old universe. It now runs about 18 min on 495 instruments.
- Crossed books (23 Nov and earlier). The matcher refuses them; no fills came from them.
- Feed silence (20 Nov, 23 Nov outages). Freshness gate held; no false fills.
- Upstox 401 loop (25 Nov). Cause not investigated further.
- Receive-time steps backwards (23 Nov). Not investigated further.

## Pending: operations
- Swap file removal: review after about a week of memlog data (about 11 Dec). The 1 GB swapfile stays until then.
- Recording cap (3 GB): check after 25 Dec.

## Operations notes
- Algo HTTP handling (5 Dec): both jobs retry 429 and 5xx with backoff (2, 4, 8, 16 s; Retry-After honoured, max 60 s),
  never 400. Each call has a 5 s connect and 20 s read timeout, so a hung call fails one instrument, not the run.
  Each run ends with one `RUN SUMMARY` line (start, end, duration, counts, retries). Helper: `ingestion/http_retry.py`.
  Backups on the VM: `~/eod_equity.pre-retry-20261205.py`, `~/minute_ohlc_job.pre-retry-20261205.py`.
  4 Dec: no 429 and no 5xx in either job. 2 Dec: the 429s are from an old June run, not current.
- Algo cron runs on weekends. On 5 Dec (Saturday) the EOD job hung for about 25 minutes (no socket progress) and
  was stopped; nothing was written. Open decision for algo's owner: skip non-trading days in the cron jobs.
- Algo EOD equity: 679 instruments return no candles on each run (3 Dec: 536 BSE_EQ, 143 NSE_EQ). Owner's decision
  (4 Dec): no fix pattern, no instrument filtering. Batching is deployed in algo's `eod_equity.py` (BATCH_SIZE 250),
  previous version kept as `eod_equity_v1.py`. Sleep stays 0.5 s (owner, 4 Dec): the Upstox limit is 500 per minute,
  and the logs show HTTP 429 in one minute job run, so a lower sleep needs a test first.
- Upstox token: pasted daily; held in backend memory only. Restart clears it.
- EOD scheduler (`app/eod/scheduler.py`): on start it waits for the next 16:30 IST trading day. A restart before 16:30
  still runs that day's EOD; after 16:30 that day's run is skipped, use POST /eod/run/{date}. A restart during the run
  would stop it midway (not tested). The run needs a token in memory at 16:30.
- 23 Nov EOD: collected manually at 18:24 (18 of 18 instruments). Finality unverified.
- 2027 holiday calendar: owner supplies it when available. Do not raise it again until then.
- Holiday list in `market_hours.py` covers 2026 only. Re-verify the list each December.
- Zero-byte recording files appear at each token paste or restart. Harmless.

## Build notes
- Backend tests: `..\.venv\Scripts\python.exe -m pytest -q` from `backend/`.
- Flutter analyze and tests: run from PowerShell. From bash, `flutter` fails with "Unable to find git".
- APK: PowerShell, `flutter build apk --debug --dart-define=LEAP_API=http://100.80.104.20:8000` (the VM), then
  `adb install -r build\app\outputs\flutter-apk\app-debug.apk`.
- Background jobs in bash lose PATH (no `tail`, `grep`, `dirname`, `powershell.exe`). Run them in the foreground.
- VM backend deploy: back up the live file, copy the changed files to `~/leap/backend`, compile, then
  `sudo systemctl restart leap`. The API binds to `100.80.104.20`, so check with that address, not 127.0.0.1.
- Start the backend with `terminal(background=true)` and a notify pattern. Never use `&` in the foreground.

## Locked decisions
- No real orders. Live order placement is a separate, explicitly approved build (not started).
- Three portfolios: Momentum, Value, Swing. Volume Scans deferred.
- Charges excluded; all results gross.
- Market hours 09:15 to 15:30 IST, continuous trading only. No auction logic.
- DAY orders cancelled at 15:30; GTC kept.
- Prices: a price is shown if its trade is within 60 s (feed, then REST). Otherwise the most recent trade on
  record is shown. The UI shows only the price. No blank while a trade exists on record.
- Valuation: a position is valued at the price from the rule above. A position is unvalued only when no trade
  is on record at all. It is never valued at cost.
- Sells: every sell is an order with its own id. Free-shares rule as above. Never changed by a new sell.
- One active stop-loss sell per trade. Limit and market sells alongside it within the free shares.
- Stop-loss rules: instant, 15-minute close, EOD close. A fired stop keeps retrying until it fills.
- EOD breach: next-open DAY limit 1% below the trigger, market after 15 min if unfilled.
- Official close from the EOD store for the EOD stop. Missing close = PENDING, never a substitute.
- Exits and stops: market sells walk the bid book from the best bid down. No book = no order.
- The first stop on a position must sit below average cost. Later moves may go above cost.
- Sizing: 1% of equity risk per trade by default, floored, capped by free cash. Manual quantity allowed.
- Open-risk warning at 5% of equity; warnings never block orders in v1.
- Trigger BUY: basis is LTP; limit at or above trigger; below trigger is rejected (app greys the button).
- Stop-loss rows in `stop_rules` are read-only history from before 25 Nov 2026.
- Stop protection is shown on the Positions card only (not on Orders).
- Watchlist footer shows 'As of' the newest trade time of the list (decided 28 Nov). No time under any card.
- Average fill price: computed by the backend on read from `executions` (no stored column). 2 decimals, half-up,
  partial fills included, string in the JSON. Owner decision, 4 Dec 2026.
- Package id `in.paresh.leap_ui` stays (changing it would reset the install and its stored token).

## Out of scope
- Closing auction and pre-open mechanics.
- eod_stability.py (KeyError on 20 Nov). Not used by the 16:30 job.
- Historical-endpoint comparison at 16:30.

## Locations
- Project root: D:\Hermes\leap (git repo, branch main, origin github.com/pareshnagore/Paper-Trading).
- Backend: backend/app (api.py, engine, store, feed, eod). Sell legs: backend/app/store/sell_legs.py.
  Price rule: backend/app/feed/prices.py. Schema migrations: backend/app/store/store.py (`_migrate_*`).
  Tests: backend/tests.
- App: leap_ui/lib. Client API: leap_ui/lib/api.dart. Sell ticket: leap_ui/lib/exit_ticket.dart.
  Navigation and profile menu: leap_ui/lib/app_shell.dart, leap_ui/lib/profile_menu.dart.
  Android: leap_ui/android/app/src/main (AndroidManifest.xml label; res/mipmap-* icons).
- Scripts: scripts/ (live_check.py, recorder_check.py, feed_gap_report.py, session_watch.py).
- Data: data/paper.db (trades), data/eod.db (official closes), data/recordings (feed frames),
  data/backup (backups taken before migrations and repairs).
- Screenshots: Screenshots/ (Dhan and Upstox references; logo_candidate_v2.png is the app icon source).
- Reference: docs/MarketDataFeed_v3.proto, docs/feed_findings.md, docs/progress.md, docs/live_test_checklist.md.
