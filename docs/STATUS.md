# Paper-trading app ("Sulfur"): status

Updated 20 Dec 2026, 08:55 IST (Chat 17). Source of truth for the project. Older notes are in
STATUS.bak-*.md files; do not work from them.

## Read first
- **Live now (as of 20 Dec 2026, 08:55 IST):** the VM runs the 9-12 Dec work plus 19-20 Dec — the readout's
  gross-P&L fields (`risk.py`, 19 Dec 23:29) and the candles endpoint (`api.py` and the new
  `feed/upstox_candles.py`, 20 Dec 08:30). Replaced files keep a backup beside them on the VM: `risk.py`
  (`risk.py.pre-pending-trail-20261210` 10 Dec, `risk.py.bak-mtm-20261219`), `api.py`
  (`api.py.pre-alert-symbols-20261210`, `api.py.pre-t2t-20261210`, `api.py.pre-master-reload-20261211`),
  `market_hours.py` (12 Dec) and the five trailing files (`*.pre-trailing-20261209`). **The 20 Dec copies of
  `api.py` and `upstox_candles.py` have no `.pre-` backup on the VM**; their predecessors are in git
  (`28f017d`). The phone has the APK built 20 Dec 14:53 (branding and the watchlist header). Journal: `leap` active, no 5xx in the retained window
  (the journal starts 19 Dec 14:30 IST, so that is the window this claim covers). EOD ran every session 14-18 Dec
  (34-39 instruments); the 15:20 reminder fired on each of those days. Recordings 2.9 GB of the 3 GB cap.
- **Deployed 9 Dec 07:15:54 IST:** the trailing stop (`TRAILING_GAP`, commit `c8b8f37`). The five backend files
  were checksum-matched to the commit before shipping (`*.pre-trailing-20261209` kept beside each), the migration
  was dry-run on a consistent copy of the live database first, then the restart ran it for real. Backup:
  `data/backup/paper-before-trailing-20261209-0715.db` (25 orders, 1 pending stop, 31 executions, 12 trades,
  integrity ok). Verified after: both stop-kind CHECKs widened, `trail_gap`/`hwm_price` on the live `orders`,
  `foreign_key_check` empty, `uq_one_active_sl` present, row counts unchanged, `/orders` serves the new fields,
  alerts empty, feed runner up. APK rebuilt and installed 07:18, phone connected to the API at once.
- **Live backend is the VM** (`vmi`, e2-micro): systemd unit `leap` (enabled, Restart=always), bound to
  `100.80.104.20:8000` (Tailscale only). Unit: /etc/systemd/system/leap.service. The VM keeps **no git
  checkout**: it runs file copies of `main`, so a deploy is a checksum-matched copy, not a pull.
  `LEAP_TOKEN_FILE` points at algo's token file. Live data: `~/leap/data/paper.db`, `eod.db`,
  `config/watchlist.txt` (copied from PC 1 Dec 06:44, sha256 verified).
- **Deployed 6 Dec 2026:** 06:25 the order-path alerts, stop sizing, protection reads and realised-P&L; 10:05
  the Volume portfolio (fourth portfolio and watchlist created on the live DB, `portfolios.max_positions`
  added); 15:05 the charges model and the cash ledger (backfill charged every existing trade: 132 rows,
  ₹685.12); 15:58 push notifications (`LEAP_FCM_PROJECT=sirious-2026` added as a systemd drop-in
  `/etc/systemd/system/leap.service.d/fcm.conf`). `leap` restarted each time (token loaded, feed runner up).
  APKs installed 06:31, 10:07, 10:15, 15:10 and 16:00. Details: Done, 6 Dec.
- **Algo's equity step (algo's project; changed on the VM 3 Dec 11:58 IST):** equity universe is the Nifty 500
  (495 names mapped to NSE_EQ), loaded in batches of 250. Saved list at `~/algo/data/reference/`. Original job kept
  as `~/algo/ingestion/minute_ohlc_job_v1.py`. Coverage on 3 Dec: 495 of 495 returned candles. Details: progress.md, 3 Dec.
- **PC backend is not used and not running.** One writer per database: the VM only.
- **Phone** (SM-E346B): APK built with `LEAP_API=http://100.80.104.20:8000`, installed 20 Dec 08:34 IST
  (charts, positions running P&L; every earlier feature included). Phone Tailscale must be on to reach the VM.
- **Upstox token:** read from algo's token file (`~/algo/auth/upstox_access_token.json`, refreshed by
  algo's 05:50 cron) by a watcher every 60 s. A Session-tab paste also works, but the file overwrites it
  within 60 s. Use one source only.
- **Memory logger:** `leap-memlog.timer` writes `~/leap/ops/memlog.csv` every 5 min (installed 1 Dec 07:21).
  Swap: `vm.swappiness` is 10 (4 Dec 2026, persisted in `/etc/sysctl.d/99-leap-swappiness.conf`) and the 1 GB
  swapfile **stays** — owner's decision 12 Dec 2026, after the review below it.
- **Swap reviewed 12 Dec 2026 (done, keep it):** 3,340 memlog samples over 11 days. Swap really was used —
  3.30 GB swapped out, 2.02 GB in, biggest single 5-min burst 299 MB — but the cost to the app measured **nil**:
  `/portfolios/{id}/readout` 353 ms with 160 MB of API pages in swap vs 342 ms after a restart brought them
  home; `/portfolios`, `/orders` and `/trades` 4-5 ms either side; 0.01% of time in memory stalls over 8 days.
  Resident need is ~65 MB, so the swapped pages were cold, not working set. Removing it would gain no speed and
  give up the spike buffer. Sub-100 MB-available samples: none; OOM kills: none.
- **Instrument master refresh:** `scripts/refresh_instrument_master.py`, cron `0 8 10 * *` in
  `pareshnagore`'s crontab (the 10th, 08:00 IST, pre-market), log `~/leap/ops/master_refresh.log`. Downloads
  Upstox's `NSE.json.gz`, refuses a truncated or wrong-segment payload (≥50k rows, ≥2,000 equity symbols, and
  no more than a fifth lost against the current file), then swaps atomically and keeps `NSE.json.gz.prev`.
  `api._master()` reloads on the file's mtime/size change, so the swap needs no service restart — verified live
  on 11 Dec (a symbol's `t2t` flag appeared and vanished with the file, process untouched). First run: 89,236 →
  90,056 rows, 2,959 → 2,983 equity symbols, moves in both directions between EQ and BE, 33 new and 9 dropped
  symbols. Series moves are the point: an EQ↔BE change silently mislabels a stock, which is what hid one from
  the add box.
- **Not verified yet:** recording cap at 3 GB under real load (2.9 GB on 20 Dec; check after 25 Dec).
- **Algo's crontab:** the `*/10` watchdog line (`sudo reboot` after two failed metadata checks) was removed on 4 Dec
  by the owner's decision. Backup: `~/crontab.bak-20261204-pre-watchdog` on the VM.
- Tests: backend **457 pass** on the PC (20 Dec; 18 candle-endpoint cases and 15 positions-P&L cases on top of
  the 436 of 12 Dec). Flutter **25 pass**, `flutter analyze` clean. On the VM only the 7 avg-fill tests were run
  (4 Dec); the full VM suite is not re-run, per the owner.
- App name is "Sulfur". Package id `in.paresh.leap_ui` stays (installs update in place; a change would
  reset the stored token).
- Build Flutter from PowerShell, not bash (see Build notes).
- Local run, only if the VM is down: from `backend/`, `..\.venv314\Scripts\python.exe -m uvicorn app.api:app --host 0.0.0.0 --port 8000`.
  Log: data\backend_api.log. Run tests from `backend/`.

## Done (built and verified)

### 19-20 Dec 2026: positions running P&L, and candlestick charts (Chat 17)

Positions first (deployed 19 Dec), then the charts the owner asked for on 13 Dec (deployed 20 Dec).

- **The readout carries the money the screen needs** (`engine/risk.py`): each position gains `pnl_gross`
  ((mark − average cost) × qty, gross of charges) and `pnl_pct` on cost basis; each portfolio gains `cost_basis`
  and `unrealised_gross`. All four are `null` when the position has no mark, so an unmarked holding counts as
  unvalued and is never valued at cost.
- **Positions screen** (`positions_page.dart`): a running-P&L line under the metrics (gross, percentage on cost
  basis), a gross total in each portfolio header, tap-to-fold groups held in session state, the Closed tab grouped
  by portfolio, folded on load, with its net total in the header, and a 15 s re-price timer that runs only while
  the Open tab is visible. Every field the old closed card showed is kept.
- **Charts** — `GET /candles/{instrument_key}?interval=day|week|5m|15m|75m&bars=N&before=YYYY-MM-DD&fresh=`,
  backed by the new `feed/upstox_candles.py`. Finished periods come from Upstox's historical candle endpoint and
  the bar in progress from its intraday endpoint; **the day interval needs that second call as well**, because the
  historical one serves finished days only, so on a trading day the newest daily bar would otherwise be
  yesterday's. Rows are merged by timestamp (the intraday copy wins), sorted, cut to `bars`, and the live mark then
  closes the forming bar — high and low widened, and only when that bar is dated today, so a finished session never
  moves under the chart. `before` pages backwards; `fresh` skips the 20 s in-process cache for a deliberate
  refresh. No local candle store and no warehouse: with no token the endpoint answers 401 with a reason and the
  screen says so.
- **Upstox range caps live in one table per interval**: 1-15 min one month per request, 16-300 min a quarter, days
  a decade, weeks unlimited. A bad interval, bar count or date is refused as 422 rather than passed on.
- **Engine**: `swm_chart` 0.25.0, a native Dart port of TradingView Lightweight Charts (Apache-2.0), confined to
  one wrapper widget (`price_chart.dart`) so the engine can be replaced by rewriting that file. It formats every
  timestamp as UTC and offers no option that covers axis, crosshair and price line together, so bars are shifted by
  the IST offset on the way in and the axis reads exchange time; before that fix a 15:25 bar printed as 09:55.
- **App wiring**: the chart opens from a watchlist symbol, an open position card and a closed trade card. A
  watchlist **row** tap no longer opens the order sheet — B and S do — because one gesture cannot mean both.
- **Refresh**: every frame re-reads its newest window every 30 s, weekdays 09:15-15:35 IST only, then merges the
  newest bars so a paged-back view keeps its place. Tapping the frame already selected forces a read past the
  cache. With the market shut the timer is silent.
- **Offered and deferred (owner, 20 Dec):** driving the forming bar from the feed's own in-memory marks through a
  memory-only endpoint polled every ~3 s, which would move the bar faster and cut broker calls by about 95%, at the
  cost of two price sources and a bar whose high/low can miss a spike between samples. Owner's decision: try the
  30 s behaviour in a live session first.
- **Verified on the phone, 20 Dec** (a Sunday, market shut): five frames draw candles and volume; paging back gave
  exactly one earlier window per left-edge hit (14 → 8 → 2 Dec, no burst); the axis reads 12:00 / 13:30 / 15:00 with
  the last bar at 15:25-15:35; exactly one candle request per chart open; the chart's last price matches that
  symbol's mark on the Positions card; tapping the selected frame logs `fresh=true`; no requests at all with the
  market shut. **Not yet seen live:** today's daily candle and the forming bar moving — both need an open session.
- **Branding (20 Dec)**: the launcher icon, the launch screen and the notification icon now come from the owner's
  own transparent artwork (a neon double-diamond), not from the old flat PNG with a grey square baked in. Source is
  `Screenshots/google-gemini-nano-banana-3-generated.png`, which is **gitignored**, so the generated resources are
  the only copies inside the repo — keep the source file with the project.
  - the mark is cropped to its alpha bounds and only ever scaled proportionally; the artwork's soft glow is
    semi-transparent, which is why the same file looks identical on any background
  - **adaptive icon** (`mipmap-anydpi-v26/`): background layer `@color/launch_background`, foreground the mark at
    57% of the 108 dp canvas in five densities. 54% looked small beside TradingView and Binance on the drawer;
    70% ran the diamond's tips into the tile edge on a squircle launcher. 57% is the settled value
  - **launch screen**: `values-v31` declares `windowSplashScreenBackground` = `#FFFFFF` plus
    `@drawable/splash_mark` (mark at 46%), the pre-12 window drawable paints the same colour with the same bitmap,
    and `NormalTheme` uses that colour too so nothing flashes between the splash and the first Flutter frame
  - **notification icon**: Android needs a monochrome silhouette, and the artwork cannot serve as one (it is a
    two-tone render; thresholded it is a white blob at 24 dp). `ic_notification.png` is a drawn double-diamond
    outline, wired into `push.dart` via `AndroidInitializationSettings` and `AndroidNotificationDetails.icon`.
    Before this the notifications fell back to the launcher art
  - the app's UI accent was **left on teal**: the owner declined switching it to the logo's blue, so icon and UI
    differ in hue by design
- **Watchlist header (20 Dec)**: the reorder and add buttons went from 48 dp to 32 dp (20 dp glyphs, no padding
  between them) so the four watchlist names get that width. 32 dp is the tap-target floor; squeezing further means
  moving the two buttons out of the row, not shrinking them again
- Tests: backend **457 pass** (18 candle-endpoint cases, 15 positions-P&L cases), Flutter **25 pass**, analyze
  clean. Commits `d8ca381` (P&L fields) and `97b04a5` (charts), pushed 20 Dec.

### 11-12 Dec 2026: instrument-master refresh and the 2027 calendar

- **`scripts/refresh_instrument_master.py`** fetches Upstox's `NSE.json.gz` and refuses to install it unless it
  parses, holds ≥50k rows and ≥2,000 equity symbols, and keeps at least four fifths of the equity count of the
  file it replaces. It writes a temp file, keeps the old one as `NSE.json.gz.prev`, then `os.replace` — a reader
  sees the whole old master or the whole new one, never half. Any failure exits 1 and leaves the live file
  untouched; cron output goes to `~/leap/ops/master_refresh.log`.
- **`api._master()` reloads on the file's mtime+size**, so the monthly swap needs no service restart. A missing
  file keeps serving the loaded copy instead of blanking the add box. Proven live: swapping the old master back
  at the same path made a symbol's `t2t` flag reappear with the process untouched.
- Cron `0 8 10 * *` in `pareshnagore`'s crontab (the 10th, 08:00 IST, pre-market) — owner's choice of cadence.
- **Why a stale dump hurts without any error:** the master decides what the add box can find and which series a
  stock sits in. A stock that moved EQ ↔ BE is silently mislabelled (that is what hid one symbol entirely), and
  new or dropped listings go unnoticed. The first run moved symbols in both directions.
- **2027 holidays:** `market_hours.HOLIDAYS_2027_TENTATIVE` — ten weekday closures. No NSE circular exists yet;
  the set is built from published tentative lists cross-checked against four other sources, and the source
  article had omitted Dr Ambedkar Jayanti (14 Apr, Wednesday) which the rest all carry. Holi is flagged as the
  one date likely to move (22 vs 23 Mar; 22 taken because NSE used the Holika Dahan day in 2026). Weekend
  occasions need no entry and are listed in a comment so a later session does not think they were forgotten.
- **Why it had to be loaded before January:** `is_trading_day` raises for a year with no calendar, and the feed,
  the 15:20 reminder and the EOD scheduler all skip on that raise. A wrong holiday costs one lost trading day; a
  missing calendar costs every day of the year until someone notices.
- Tests: `test_market_hours.py` gains 2027 loading, the holiday dates, neighbouring trading days and a
  `next_open` walk over the 14-15 Apr pair; the "unknown year" case moved to 2028. Backend 436 pass.
- Deployed `market_hours.py` 12 Dec (backup beside it). Adjust against the official circular when it appears.

### 10 Dec 2026: four screen fixes (deployed 22:58 IST, APK 23:00)
- **Order sheet: the order's share of the portfolio** is measured against **total funds (equity: cash plus the
  marked value of open positions)**, not against free cash. Measured against free cash one order read as a huge
  "used" slice of a half-empty purse. The line now reads `Free in <portfolio>: ₹X · Y% of ₹Z total`, the same
  base the 1%/5% risk rules use.
- **Alerts name the symbol**, not the trade id, in every one of the six lists: `GET /alerts` attaches `symbol`
  to each row (two lookups for all lists, never one per row), and the app falls back to the instrument key if a
  row ever arrives without one.
- **Trade log carries dates and sorts newest first**: an open row shows `entered <dd MMM yyyy>`, a closed row
  `exited <dd MMM yyyy>`. All three tabs sort descending on the exit date when there is one and the entry date
  when there is not, so All mixes the two meanings the way the owner asked (undated, never-filled ideas last).
- **The watchlist tab survives leaving the screen.** The shell rebuilds the page on every tab change, so the
  selected list is remembered in a process-level variable (`kLastWatchIndex`): coming back reopens the same
  list, and a cold start still begins at the first one.
- **Symbol search covers the BE (trade-for-trade) series too**: a stock sitting in BE was invisible in the add box
  although the master had it all along, because the search kept only `instrument_type == "EQ"`. Search now reads
  EQ + BE (2,959 symbols, 195 trade-for-trade), each BE hit is tagged `T2T` in the results, and add-by-typing
  resolves through the same master so the key comes from the ISIN. **Decided (owner, 10 Dec): tag only** — the
  paper rules stay series-blind, so an intraday stop on a T2T stock may exit the same day; the exchange would
  allow delivery only. The tag is the warning, and nothing in the engine pretends otherwise. Series membership
  changes month to month, so the tag follows the master, not a stored list.
- Tests: backend 436 pass (the 25 trailing-stop cases, alert symbols, BE search and flagging, the master reload,
  the 2027 calendar), Flutter 24 pass, `flutter analyze` clean.
  `api.py` deployed alone (backup `api.py.pre-alert-symbols-20261210`); APK rebuilt and installed 23:00.

### Trailing stop (TRAILING_GAP) (9 Dec 2026, deployed 07:15 IST)

Owner's call: the gap is quoted in **rupees per share** (not a percentage), the high-water mark **carries
across the session close**, and the buy sheet may carry a trailing bracket.

- **Rule:** the owner gives a gap, not a trigger. Trigger = highest LTP since armed − gap, checked on every
  quote like Instant, and it moves **up only**. `orders.trigger_price` keeps holding the live stop, so the
  fired path, the alerts, the thin-book retry and every screen read it like any other stop-loss. Two new
  columns carry the state: `trail_gap` and `hwm_price`.
- **The high is stored on the order**, so a restart does not reset the trail, and a GTC trailing stop resumes
  the next morning at yesterday's high minus the gap. Trail moves are not audited one by one (a fast market
  would write thousands of rows); the order row holds the live values and the fired `SL_TRIGGERED` audit row
  records the final high and gap.
- **No new exit path:** a fired trailing stop becomes the same WAITING_TRIGGER → PENDING market sell that walks
  the bid book and retries on a thin book. No new alert, no new push.
- **Validation:** gap positive and smaller than the anchor; a trailing stop on a position needs a live price to
  anchor to (refused otherwise, fail closed). The "first stop must sit below average cost" rule is **skipped**:
  a derived trigger can legitimately sit above cost and lock a gain, and it can never sit above the market by
  construction.
- **Editing:** a new gap re-derives the stop from the stored high (not from today's price), quantity-only edits
  keep the gap, a smaller gap that would put the stop at or above the last price is refused, and switching to
  another rule clears the gap and the high. Instant → trailing anchors at the live price.
- **Buy sheet bracket:** a trailing gap can be attached to a limit buy. It is stored in `pending_stops` with a
  gap and **no trigger**, and arms on the first fill as `fill price − gap`. Anchoring to the fill (not to the
  limit) means a fill far below the limit cannot create a stop above the market; the fill price arrives through
  `sell_legs.convert_pending_stop(conn, trade_id, arm_price)` from `store.apply_snapshot`.
- **Migration** (`store._migrate_trailing_stops`): a CHECK cannot be altered, so `orders` and `pending_stops`
  are rebuilt the safe way (create `_new`, copy the shared columns, drop, rename the new table into place —
  never renaming the live table, which would rewrite the child foreign keys). New columns arrive in the same
  transaction; `idx_orders_trade` / `idx_orders_status` are recreated and `_ensure_sl_index` rebuilds the
  one-active-stop index; `PRAGMA foreign_key_check` runs after. Idempotent.
- **UI:** fourth chip **Trail** on the sell sheet (segments shortened to Instant / 15-min / EOD / Trail); the
  trigger field becomes **Trail gap (₹ per share)**. The stop chip reads `Trail 10 @ 1440`, the orders list
  reads `Stop ₹1440 · Trail ₹10`, and the protection card in the order sheet offers "Trailing gap" in its rule
  dropdown. The buy sheet's stop field gets a one-tap "Fixed stop / Trailing stop" switch once a value is typed,
  and the risk line reads a gap as the per-share risk.
- Tests: backend **430 pass** (25 new in `tests/test_trailing_stop.py`: placement, gap rules, trail up-only,
  fire and fill, restart, closed-position no-op, every edit path, pending arming, the migration on a legacy
  database, and the risk readout with a stop that has no price yet). Flutter 24 pass, `flutter analyze` clean
  (3 new client tests assert the request bodies).
- **10 Dec, fixed and deployed 22:36 IST — the readout crashed the whole portfolio screen.** A pending
  trailing stop has no trigger price until the arming fill (by design), and `risk._current_stop` still did
  `Decimal(cur["trigger_price"])`, so `/portfolios/{id}/readout` and `/summary` answered 500 for every
  portfolio containing any trade — the app showed no cards and no positions. A buy that had not filled yet,
  carrying a trailing bracket, was enough. A stop with no price is now reported as one: `TradeRisk.stop` and
  `planned_risk` stay None and it adds no open risk. `risk.py` only, backup `risk.py.pre-pending-trail-20261210`;
  all four portfolios answer 200 afterwards. Lesson recorded: a nullable column added for a new rule must be
  audited at every read site, and a text-to-Decimal conversion is the usual crash point.
- Migration rehearsed on a copy of the real `data/paper.db` (`scripts/migrate_copy_check.py`): 21 orders,
  1 pending stop, 28 executions and 12 trades intact, both CHECKs widened, `foreign_key_check` empty, indexes
  rebuilt, and a trailing stop set and trailed on a real open position.
- **Deployed 9 Dec 07:15:54 IST** (before the 09:15 open): the five changed backend files were first proved
  identical to commit `c8b8f37` and to `6d20374` before the copy, then installed as `.new` with a compile step
  and moved in; the migration was dry-run on a consistent copy of the live database (rows identical, CHECKs
  widened, `foreign_key_check` empty) before `systemctl restart leap`. Backup
  `data/backup/paper-before-trailing-20261209-0715.db`; every replaced file kept as
  `<file>.pre-trailing-20261209`. After the restart: `trail_gap` and `hwm_price` exist on the live `orders`,
  `uq_one_active_sl` is present, row counts unchanged, `/orders` serves the new fields, alerts empty, feed
  runner up, reminder re-armed for `2026-12-09T15:20:00+05:30`. The live database had no open positions, so the
  trial stop in the dry run created none (expected). APK rebuilt with `LEAP_API=http://100.80.104.20:8000` and
  installed 07:18; the phone was talking to the API (`/session/status`, `/push/token`, watchlist quotes) within
  seconds.

### Simplification pass, and the 7-8 Dec fixes (8 Dec 2026, deployed)

Owner's request was "simplify the codebase keeping whole functionality as is". The refactors were
behaviour-preserving with the suite green at every step; the bugs found on the way were fixed separately,
each with a test that fails without the fix.

- Schema and migrations run once per process and path (`store._schema_ready`, `reset_schema_cache()`).
  `PRAGMA journal_mode = WAL` (a property of the file) and the 250-line schema were being paid on every
  open. Open cost 4.1 ms -> 1.3 ms. Three tests manufacture a legacy database and now reset the cache.
- `_db()` contextmanager across the API handlers (`api.py` 1434 -> 1358 lines). `WATCHLIST_NAMES = PORTFOLIOS`;
  the watchlist name list is read once per poll instead of four blind `INSERT OR IGNORE`; the quotes endpoint
  reuses the REST dict it already fetched. `ledger._replay` is the single moving-average replay behind
  `trade_book()` and `position()`. Dead Flutter widgets and four private money formatters deleted
  (`screens.dart` 430 -> 106 lines). Shared fixtures (`client`, `KEY`, `_depth_body`) moved to `conftest.py`.
  Net -383 lines.
- **EOD instrument list was frozen at startup**: a symbol added during the session was never collected that
  night. Resolved per run now.
- **The "would fire at once" stop gate existed on one door only** (`POST /trades/{id}/stops`). `POST /orders`
  with an attached stop, `PATCH /orders/{id}` on an SL and the app's sell edit bypassed it. One rule now
  (`sell_legs.check_not_breached`), fed with the trade's last price.
- `market_hours` day walk had forward and backward strictness inverted; fixed in the single walk behind
  every open/close lookup.
- DP charge rows named the instrument key (`NSE_EQ|INE002A01018`). `charges.compute()` takes a label, with a
  one-time `dp_basis_symbol` backfill; live rows read `ANANTRAJ`.
- **A trade is open only if something is live.** `GET /trades` returns `has_live_order` (a working order, or
  a stop waiting for its fill). The app's Open filter is `open_qty > 0 or has_live_order`; a never-filled,
  cancelled idea now reads "no live order: nothing filled, nothing working" instead of posing as a position.
  The stored status is untouched: `PENDING` is history, not a claim that an order is waiting.
- **Watchlist add is a type-ahead**: `GET /instruments/search?q=` over the cached NSE master (symbol prefix
  first, then symbol or company-name match, 5 hits). The add box waits 250 ms after typing, lists the matches
  and adds on tap; typing a full symbol still works. The list scrolls under the fixed box (it overflowed by
  18 px once the keyboard was up).
- **Four portfolio names fit one row**: 12 pt labels with tight padding on the watchlist TabBar, the trade-log
  control and the order sheet (they were truncated, wrapped and clipped respectively). The trade log keeps
  both of its controls above the list, so "No Open trades." reads where the trades would be.
- **Buy sheet shows the risk to the stop**: `Risk to stop Rs X . Y% of <portfolio> equity`, plus
  `1% cap ~ N shares` when the quantity exceeds the sizing rule and `Portfolio risk after this X%` when the
  trade would take aggregate open risk past 5%. Base is portfolio equity (the base the 1%/5% rules already
  use), charges are excluded on purpose, and the wording is "to stop" because a market exit is not a fill
  guarantee. The readout publishes `risk_pct_per_trade`, so the 1% rule lives in one place.
- **15:20 IST reminder every trading day** (`app/push/reminders.py`, inside the API process): push
  `Volume scan` / "Check Volume Scan in Chartink", keyed `SCAN:<date>` so a restart cannot repeat it. Weekend,
  holiday and unknown-year days are skipped; an unknown year logs and moves on instead of raising.
- The funds and risk lines retry the readout once: a cold start on mobile data dropped the first request and
  the sheet showed "Free cash unavailable".
- Tests: backend 402 pass (388 before; 7 in `tests/test_reminder.py`, 2 for the live-order filter and the
  instrument search). Flutter 21 pass, `flutter analyze` clean.
- Deployed 8 Dec: VM pulled `6d20374`, `app/` rsynced, service restarted 22:21:35
  (`reminder: next at 2026-12-09T15:20:00+05:30`); APK installed 22:23 and again 22:35 after the wording change.
- Live day 8 Dec (owner did not trade): feed 09:15:02.9 -> 15:30:00.6, 150,071 frames, last exchange packet
  15:29:59.688, so no pre-close freeze inside 15:20-15:30. EOD 16:30 collected all 25 watchlist instruments,
  no daily-close stop waiting. The day-summary push was correctly withheld (no fills, no charges, no open
  positions); the 7 Dec summary had been delivered at 16:30.

### Push notifications (6 Dec 2026, deployed)

Backend sends through the same Firebase project the Sirious app used (`sirious-2026`); leap is a second
Android app inside it, so no new project, billing or key file was created. The VM's service account
(`601472776894-compute@developer.gserviceaccount.com`) was granted `roles/firebasecloudmessaging.admin` on
that project, and the access token comes from the instance metadata server — no firebase-admin dependency.

- Transport (`app/push/fcm.py`): FCM HTTP v1, one call per token. `UNREGISTERED`/404 marks the device token
  dead; every failure is recorded and never raised, so a push cannot affect trading.
- Outbox (`app/push/outbox.py`): a fill or a state change writes an event row **inside its own transaction**;
  a sender thread drains it. `dedupe_key` is UNIQUE, so one push per event, ever (owner's decision: no
  repeats). Events that fail three times are left alone rather than retried forever.
- Watcher (`app/push/watcher.py`): scans every 20 s and emits what the Alerts screen derives — position with
  no stop, stop fired but not filled, daily stop awaiting the close, partly-filled exit, rejected order,
  matcher failure (session only) and an exit order that expired at 15:30 (after the close only).
- Events pushed: buy and sell fills, the above conditions, and the 16:30 day summary (fills, charges, open
  positions, unprotected count per portfolio — no price is invented after the close).
- Tap routing: the notification carries `route=alerts`; the app opens the Alerts screen.
- Foreground delivery: Android shows nothing for a message that arrives while the app is on screen, so the
  app posts it itself through `flutter_local_notifications` on the same `leap_alerts` channel (high
  importance). The channel is created by the app at startup, because a channel id Android has never seen
  makes it fall back to its own channel.
- App: `firebase_core` + `firebase_messaging` + `flutter_local_notifications`, `google-services.json`,
  `POST_NOTIFICATIONS`, token registered on launch and on refresh via `POST /push/token`. Widget tests pass
  an `Api`, and push setup only runs when the app builds its own client, so tests never touch Firebase.
- Routes: `POST /push/token`, `GET /push/status`, `POST /push/test`.
- Tests: 12 in `tests/test_push.py` (dedupe, one-send-only, dead token, retry cap, session window, fill hook,
  watcher events, EOD summary). Backend 388 pass.
- Verified: token registered from the phone (`tokens: 1`); `POST /push/test` returned `delivered: true`; the
  notification appears in the shade both with the app in the foreground (local notification) and in the
  background (system FCM notification), on the `leap_alerts` channel.
- **Build gotchas** (both cost a failed build): with AGP 9.1 the `firebase_core` module fails with "Could not
  close incremental caches ... compileDebugKotlin", fixed by `kotlin.incremental=false` in
  `android/gradle.properties`; and `flutter_local_notifications` needs `compileSdk = 37` plus core library
  desugaring (`desugar_jdk_libs 2.1.5`), both set in `android/app/build.gradle.kts`. Build time only.



### Charges and the cash ledger (6 Dec 2026, deployed 15:05 IST)

Charges are now events: a row per component appended when a fill lands, and portfolio cash subtracts
them. Every rupee figure in the app is net of what Upstox would have taken.

- Rates (Upstox calculator, equity, NSE, in `app/engine/charges.py` as one dict): brokerage ₹20 per
  executed order both sides; STT 0.1% on delivery buy and sell, 0.025% on an intraday sell only;
  exchange 0.00345%; SEBI 0.0001%; GST 18% of (brokerage + exchange + SEBI); stamp duty buy side only,
  0.015% delivery and 0.003% intraday; DP ₹13.5 + 18% GST = ₹15.93 per scrip per sell day, delivery only.
- Delivery versus intraday is decided **per share, FIFO**: a sell consumes the oldest shares first and a
  share bought earlier the same IST day is intraday. A mixed sell splits its STT and stamp duty.
- What is charged when: a BUY fill pays brokerage, exchange, SEBI and GST at once. STT and stamp duty
  depend on how long the shares are held, so they are charged on the sell that consumes them, for both
  legs. No charge row is ever revised or refunded, so the ledger stays append-only.
- Consequence while a position is open: its buy-side STT and stamp are not charged yet. The readout
  reports that as `charges_pending` (Value portfolio's open 20 shares: ₹10.30).
- Measured example (₹1,00,000 buy and sell): delivery ₹286.51 (0.29% of the position), intraday ₹83.58
  (0.08%). A 1% stop is about 0.71% net on a delivery round trip.
- Backfill: the one-time migration charged every existing trade (flag `charges_backfilled_v1` in
  `schema_meta`). 132 rows, ₹685.12 total: Momentum ₹268.97, Value ₹251.85, Swing ₹164.30, Volume nil.
  Momentum's realised went from −132.55 gross to −401.52 net, ROI −0.08%.
- API: `GET /ledger?portfolio_id=&limit=` (opening capital, fills, one row per charge component, running
  balance; balance over the whole history so it ties to cash); per-trade `charges` and `realised_net` on
  `GET /trades` and `GET /trades/{id}`; readout gains `realised_net`, `charges_total`, `charges_open`,
  `charges_pending`, `return_pct`; summary gains the same plus `total_pnl_net` (equity − capital) and a
  net `roi_pct`; `GET /portfolios` gains `charges`.
- Tests: 13 engine/store/readout cases in `tests/test_charges.py` (both Upstox tables exactly),
  6 API cases in `tests/test_charges_api.py`. Backend 376 pass.

### Screens (6 Dec 2026, deployed)

- **Analytics removed.** It read the same readout as Portfolios; its figures now live on the portfolio
  cards (return and ROI are net, sub-line names the charges paid).
- **Journal became Trade log:** every trade of a portfolio, filtered All/Open/Closed; a closed row shows
  gross, charges and net, and the tap-through detail repeats the three figures.
- **Ledger is new:** capital, fills and the charge breakup with a running balance per portfolio.
- **Alerts renders every list the API serves**, including open position with no stop, an exit order that
  expired unprotected at 15:30, and an order whose matching failed.
- **Positions unchanged** (owner's decision, 6 Dec): Open and Closed tabs, and the Closed card now shows gross,
  charges and net instead of a single gross figure. Superseded 19 Dec 2026 (running P&L, grouped and foldable
  sections — see above).
- **Badge on the profile avatar** with the number of outstanding alert items.
- Display rule: capital figures are whole rupees with Indian grouping; prices keep two decimals;
  percentages two. Shared helper `lib/format.dart`.
- Flutter: 21 tests pass, `flutter analyze` clean.


### Order-path alerts and stop sizing (6 Dec 2026, deployed 06:25 IST)
- Matcher failures are recorded per order and shown in `GET /alerts` as `matcher_failures` (instrument,
  error, count, first and last time). One order failing no longer stops the others on that snapshot. The
  entry clears on that order's next good snapshot, and entries for orders that are no longer active are
  dropped. The first failure per order writes one `MATCH_FAILED` audit row (durable, no row per tick).
- Exit All Now refuses on a stale feed (`409 FEED_STALE`) and cancels nothing — the market-buy gate.
- A stop armed from a pending stop, or set without a quantity, follows later buy fills of the same entry
  (`orders.qty_follows_fill`, audited `STOP_RESIZED`). A quantity the user sets or edits pins it, so a
  deliberate partial stop is never resized. Growth applies only while the stop is WAITING_TRIGGER.
- `GET /alerts` gains `expired_exits`: a DAY sell that expired at the latest 15:30 cutoff while shares are
  still open and nothing protects them. Today's expiries only: empty again at the next trading day's cutoff,
  or sooner if the position is closed or protected. `origin` is NEXT_SESSION_EXIT or DAY_SELL.
- The cached last book is dropped on a feed reconnect and when a new token starts, so depth from before an
  outage cannot fill an exit. Per-instrument book age is not gated: a quiet symbol holds an old book while
  the feed is alive, and gating it would refuse normal exits.
- Live data: the last active `stop_rules` row (`sr_4a71db73`, trade `tr_e74c5593`, CLOSED, no shares) retired
  with `superseded_by=RETIRED_CLOSED_TRADE` and an audit row; no SL order was needed. No runtime code reads
  `stop_rules` — only the already-gated one-time migration. Backup
  `data/backup/paper-before-stop-rule-retire-20261206-053820.db`.
- Code: `backend/app/api.py`, `backend/app/store/store.py`, `backend/app/store/sell_legs.py`,
  `backend/app/store/schema.sql`; tests `backend/tests/test_ops_alerts.py` (13). Suite 343 pass.
- Deployed 6 Dec 06:25 IST: the four files above plus `backend/app/engine/risk.py`, then `leap` restarted
  (token loaded from the algo file, feed runner up). Backups of the replaced files:
  `~/leap/backend-backup-20261206/` on the VM. The column migration ran at connect (`qty_follows_fill`
  present, `PRAGMA foreign_key_check` clean). Served checks: `/alerts` returns the new keys; the readout
  carries `realised_gross` at 2 decimals.

### Volume portfolio (6 Dec 2026, deployed 10:05 IST)
- A fourth portfolio **Volume**, ₹5,00,000, plus a fourth watchlist of the same name. Both are created at
  startup; the app's watchlist tabs, portfolio tabs and Journal dropdown carry it (Volume is the fourth).
- Slot cap lives on the row: `portfolios.max_positions` (nullable, `ALTER TABLE` migration; existing
  portfolios get NULL). Volume is created with 5; the other three have none.
- Slots in use = a trade holding shares, or a trade with a working buy and no fill. An abandoned trade
  (created, never filled, no working order) does not count; a fully exited trade frees its slot. Buying
  more of an existing trade is a second order on the same trade, never a new slot.
- `POST /trades` refuses a sixth new position in Volume (`409`: "Volume already has 5 of 5 positions
  open"). The order sheet shows `Slots in Volume: 3 of 5`, and when full it is the backend's reason that
  it shows; a new-position buy is disabled.
- `GET /portfolios` returns `max_positions`; the readout returns `slots_used` and `slots_limit`.
- `_watchlist_keys()` now also subscribes instruments with a **held position**, so a symbol removed from
  every list keeps its mark (and the portfolio keeps its value) after a backend restart. Before this, the
  mark survived only until the next restart.
- The Portfolios, Positions and Trade pages grouped by a hardcoded three names; they now list every portfolio
  the backend returns (known names first, any others after), so the Volume card and section appear.
- No quantity prefill (owner's decision): he types the quantity, and the funds line disables the order
  when free cash cannot cover it. No 1% risk sizing for this portfolio. No volume data in the app —
  Chartink stays the scanner; no new exit types.
- Code: `backend/app/api.py`, `backend/app/store/store.py`, `backend/app/store/schema.sql`,
  `backend/app/engine/risk.py`; tests `backend/tests/test_volume_portfolio.py` (9). Backend 357 pass.
  App: `watchlist_page.dart`, `order_sheet.dart`, `screens_more.dart`, `theme.dart`; Flutter 17 pass,
  analyze clean.
- Deployed 6 Dec 10:05 IST: `api.py`, `engine/risk.py`, `store/store.py`, `store/schema.sql`; `leap` restarted.
  Backups in `~/leap/backend-backup-20261206b/`. Verified on the live DB: `Volume` portfolio at ₹5,00,000 with
  `max_positions` 5 (others NULL), a `Volume` watchlist, readout `slots_used 0 / slots_limit 5`, column added,
  foreign keys clean. APK rebuilt and installed 10:07.

### Pre-fill protection in the order sheet, and realised P&L on Analytics (6 Dec 2026, deployed)
- `GET /orders` and `GET /trades/{id}` now carry `stop`: the trade's protection as the app shows it —
  an active stop-loss (`state: ORDER`) or one set before the entry fills (`state: PENDING_ENTRY`), null
  when there is none. One lookup per distinct trade in the order list, not per order.
- The order-edit sheet (unfilled buys) shows a Protection card with the rule and price, and lets the stop
  be set or changed there through `POST /trades/{id}/stops`; the planned entry is the order's own limit
  (or trigger) price. Before the fill this is the pending stop, after it a stop-loss sell.
- `GET /portfolios/{id}/readout` gains `realised_gross`: the portfolio's realised figure, summed in
  `Decimal` from the cached per-trade values (partial exits included). The Analytics screen shows it.
- Code: `backend/app/api.py`, `backend/app/engine/risk.py`; tests `backend/tests/test_trade_reads.py` (5).
  App: `leap_ui/lib/order_sheet.dart`, `screens_more.dart`, `api.dart`; `test/api_test.dart` (1 new).
  Backend suite 348 pass, Flutter 17 pass, `flutter analyze` clean.
- APK rebuilt and installed 6 Dec 06:31 (`adb install -r`, package `in.paresh.leap_ui`, kept). The protection card
  has been in daily use since.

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
- DAILY_CLOSE stop path verified live: a stop breached at one EOD, the NEXT_SESSION DAY limit filled 20 shares
  at the next open (09:15:13), and the trade closed with gross P&L recorded.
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
- Live-feed behaviour is covered by daily use since.

### Mid-session subscription (28 Nov 2026)
- Adding a watchlist symbol, a trade or an order subscribes it on the live feed at once
  (`_subscribe_live`). Before this, a new symbol waited for a backend restart.
- In practice: a symbol added during a session starts showing quotes without a restart.

### Positions: Open and Closed tabs (27 Nov 2026)
- Open tab (default): open positions by portfolio, with Exit on each card. Stop shown on the card.
- Closed tab: closed trades across all portfolios, newest exit first. Each card shows exit date, portfolio,
  exit method (Stop hit or Manual exit), holding period and realised P&L (gross).
- `GET /trades` returns status, symbol, realised P&L, opened and closed times, and exit method (STOP if a
  stop-loss sell fired, else MANUAL).
- Installed on the phone 27 Nov; in daily use since.

### Navigation (28 Nov 2026)
- Bottom bar: Watchlist, Orders, Positions, Portfolios. Session moved out of the bar.
- Profile avatar (top-left) opens Journal, Analytics, Alerts and Session.
- Built, analyzed and in daily use on the phone.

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
- The `TRAILING_GAP` stop firing and filling (built 9 Dec, never triggered on the live feed; instant and
  daily-close stops have both fired and filled for real).
- Reconnect backoff fix in the feed worker (grows on silent connections; resets only after a frame).

## Pending: build (v2)
- **Nothing is planned.** The trailing stop (9 Dec) and push alerts (6 Dec) closed the earlier list, and charts with
  the positions running P&L shipped 19-20 Dec. Live order placement is **out of scope** by the owner's standing
  decision, re-confirmed 12 Dec 2026.

## Deferred (owner said later)
- **Custom watchlists** (design agreed 6 Dec, not built). Lists would become rows the user creates in the app, with
  only Momentum, Value, Swing and Volume permanent (their portfolios depend on the names); a `portfolio_id` per row
  so the order sheet opens on a remembered portfolio; no rename, delete with confirmation; symbol search
  `GET /instruments/search?q=` feeds the add dialog; no new portfolios from the app. Owner, 19 Dec 2026: "I don't
  want to build custom watchlist now. I am good with 4 watchlists. if I need in future, will tell you to build it."
  Trigger: the owner asks for it.
- **Faster chart movement from the feed's marks** (see Done, 19-20 Dec). Trigger: the owner reports that 30 s feels
  slow in a live session.

## Accepted v1 gaps (agreed; not scheduled)
- The last-book cache is in memory: the first exit after a backend restart waits for a fresh book.
- Market-buy cash check uses the last book; a live fill is not yet verified.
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
- Recording cap (3 GB): check after 25 Dec (2.9 GB on 20 Dec, so the prune is due any session now).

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
- 2027 holiday calendar: loaded as `HOLIDAYS_2027_TENTATIVE` (12 Dec 2026) from published tentative lists, since
  NSE has published no circular yet. When it does: diff against the official dates and adjust — Holi (22 vs
  23 Mar) and the moon-dependent Ids are the ones most likely to move.
- Holiday list in `market_hours.py` covers 2026 (verified) and 2027 (tentative). Re-verify each December and load
  the next year before 1 January — a year with no calendar makes `is_trading_day` raise and silently stops the
  feed, the 15:20 reminder and EOD.
- Zero-byte recording files appear at each token paste or restart. Harmless.

## Build notes
- Backend tests: `..\.venv\Scripts\python.exe -m pytest -q` from `backend/`.
- Flutter analyze and tests: run from PowerShell. From bash, `flutter` fails with "Unable to find git".
- APK: PowerShell, `flutter build apk --debug --dart-define=LEAP_API=http://100.80.104.20:8000` (the VM), then
  `adb install -r build\app\outputs\flutter-apk\app-debug.apk`.
- Background jobs in bash lose PATH (no `tail`, `grep`, `dirname`, `powershell.exe`). Run them in the foreground.
- `dart format` on an existing file reflows the whole file (80-column wrapping), which turns a small change into a
  large whitespace diff. Format only new files; edit existing ones with patches.
- An adaptive icon masks whatever sits in the 108 dp box, so a diamond-shaped mark must stay near 57% of the canvas
  or its tips are clipped by round masks; a mark that fills the tile like other apps' icons will lose corners on a
  Pixel-style launcher and look right only on a squircle one. Check the drawer next to real icons before settling.
- Android 12+ ignores `android:windowBackground` for the launch screen: the colour has to be declared again in
  `values-v31/styles.xml` as `windowSplashScreenBackground`, with `windowSplashScreenAnimatedIcon` pointing at a
  drawable. `android:postSplashScreenTheme` is **not** a platform attribute (it belongs to the androidx
  splashscreen library) and fails resource linking; Flutter's engine dismisses the platform splash itself.
- A status-bar notification icon must be a flat silhouette. A rendered or two-tone logo becomes a blob at 24 dp, so
  draw a matching one-colour mark instead and wire it in both `AndroidInitializationSettings` and
  `AndroidNotificationDetails.icon`.
- VM backend deploy: back up the live file, copy the changed files to `~/leap/backend`, compile, then
  `sudo systemctl restart leap`. The API binds to `100.80.104.20`, so check with that address, not 127.0.0.1.
- Start the backend with `terminal(background=true)` and a notify pattern. Never use `&` in the foreground.

## Locked decisions
- No real orders. Live order placement is out of scope; the owner re-confirmed this on 12 Dec 2026 ("we are not
  doing live orders"). It would be a separate, explicitly approved build.
- Four portfolios: Momentum, Value, Swing and Volume (Volume added 6 Dec 2026, five slots).
- Charges modelled on Upstox equity rates (NSE) and deducted from portfolio cash; every figure shown is net.
  Rates live in one dict in `app/engine/charges.py`. Delivery versus intraday is decided per share, FIFO on
  the IST date; buy-side STT and stamp are charged on the exit that consumes the shares.
- Screens (6 Dec 2026): Analytics removed and folded into Portfolios; Journal became Trade log
  (All/Open/Closed, gross + charges + net); Ledger added as the place for the charge breakup; Positions
  keeps both Open and Closed tabs; Alerts renders every list the API serves; the avatar badge counts them.
- Numbers on screen (6 Dec 2026): capital figures are whole rupees with Indian grouping, prices keep two
  decimals, percentages keep two.
- Market hours 09:15 to 15:30 IST, continuous trading only. No auction logic.
- DAY orders cancelled at 15:30; GTC kept.
- Prices: a price is shown if its trade is within 60 s (feed, then REST). Otherwise the most recent trade on
  record is shown. The UI shows only the price. No blank while a trade exists on record.
- Valuation: a position is valued at the price from the rule above. A position is unvalued only when no trade
  is on record at all. It is never valued at cost.
- Sells: every sell is an order with its own id. Free-shares rule as above. Never changed by a new sell.
- One active stop-loss sell per trade. Limit and market sells alongside it within the free shares.
- Stop-loss rules: instant, 15-minute close, EOD close, and trailing (gap in rupees per share, trigger = highest
  LTP since armed − gap, moves up only, the high survives a restart and the session close). A fired stop keeps
  retrying until it fills.
- A stop set before the fill arms at the fill price, not at the order's limit (owner, 9 Dec 2026).
- Trade-for-trade (BE series) stocks are searchable and tagged `T2T` in the add box, but the paper rules stay
  series-blind: a same-day exit on such a stock is possible here while the exchange would allow delivery only
  (owner, 10 Dec 2026 — the tag is the whole mitigation).
- The 1 GB swapfile stays; `vm.swappiness` stays at 10 (owner, 12 Dec 2026, after the review in Read first).
- Charts read **Upstox REST only**: no warehouse fallback and no local candle store, and a missing token gives an
  empty chart with a one-line reason rather than a substitute series (owner, Chat 17: "let's build with rest-first.
  no BQ fallback … if token not available then its blank").
- Chart frames are **5m, 15m, 75m, D and W** — 75 minutes rather than 1 hour because it divides the 375-minute
  session evenly (owner's correction, Chat 17). Candles are never built from ticks ("so we don't use ticks, that's
  settled").
- A chart re-reads its newest window every **30 s**; the faster mark-driven route was priced and is deferred until
  the owner has tried 30 s in a live session (owner, 20 Dec 2026).
- The chart opens from the watchlist **symbol**, an open position card and a closed trade card. A watchlist row tap
  does not open the order sheet; B and S do (owner, Chat 17).
- The icon and launch screen sit on **white** with the mark inset, and the app's **UI accent stays teal** — the owner
  asked for the light field and declined re-seeding the theme to the logo's blue (Chat 17, 20 Dec 2026).
- EOD breach: next-open DAY limit 1% below the trigger, market after 15 min if unfilled.
- Official close from the EOD store for the EOD stop. Missing close = PENDING, never a substitute.
- Exits and stops: market sells walk the bid book from the best bid down. No book = no order.
- The first stop on a position must sit below average cost. Later moves may go above cost.
- Sizing: 1% of equity risk per trade by default, floored, capped by free cash. Manual quantity allowed.
- Open-risk warning at 5% of equity; warnings never block orders in v1.
- The 16:30 day-summary push is silent on a day with no fills, no charges and no open positions
  (owner, 8 Dec 2026). Silence means nothing happened, not that the job failed.
- A 15:20 IST reminder, "Check Volume Scan in Chartink", fires every trading day from the API process
  (owner, 8 Dec 2026).
- Risk on the buy sheet is measured to the stop, as a share of that portfolio's equity, excluding charges
  (owner, 8 Dec 2026). The 5% aggregate warning shows only the percentage, without the threshold in the text.
- Trigger BUY: basis is LTP; limit at or above trigger; below trigger is rejected (app greys the button).
- Stop-loss rows in `stop_rules` are read-only history from before 25 Nov 2026.
- Volume (scan) portfolio, owner 6 Dec 2026: ₹5,00,000, five slots, about ₹1 lakh per position, no 1% risk
  sizing, no quantity prefill (he types it), holding period free. The five-slot cap is enforced at trade
  creation through `portfolios.max_positions` (5 for Volume, NULL elsewhere).
- Stop protection is shown on the Positions card. The order-edit sheet of an unfilled buy shows it too and
  can set or change it (6 Dec 2026); Orders still shows no stop column.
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
  Charts: leap_ui/lib/chart_page.dart (the screen) and leap_ui/lib/price_chart.dart (the only file that knows the
  chart package), backend/app/feed/upstox_candles.py plus `GET /candles/{key}` in api.py. Brand assets:
  leap_ui/android/app/src/main/res (mipmaps, `mipmap-anydpi-v26/`, `drawable-nodpi/splash_mark.png`,
  `values/colors.xml`, `values-v31/styles.xml`); the source artwork stays in the gitignored `Screenshots/`.
  Navigation and profile menu: leap_ui/lib/app_shell.dart, leap_ui/lib/profile_menu.dart.
  Android: leap_ui/android/app/src/main (AndroidManifest.xml label; res/mipmap-* icons).
- Scripts: scripts/ (live_check.py, recorder_check.py, feed_gap_report.py, session_watch.py,
  refresh_instrument_master.py — the monthly master refresh, migrate_copy_check.py — migration rehearsal on a DB copy).
- Data: data/paper.db (trades), data/eod.db (official closes), data/recordings (feed frames),
  data/backup (backups taken before migrations and repairs).
- Screenshots: Screenshots/ (Dhan and Upstox references; logo_candidate_v2.png is the app icon source).
- Reference: docs/MarketDataFeed_v3.proto, docs/feed_findings.md, docs/progress.md, docs/live_test_checklist.md.
