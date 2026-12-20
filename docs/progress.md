# Paper-trading progress log

One entry per Hermes conversation. Newest first. Each entry lists what was built, decided, and left open. Detailed status is in docs/STATUS.md.

---

## Paper-trading session, 13-20 Dec 2026 (Chat 17: candlestick charts from Upstox REST, positions running P&L)

**Asked for:** 13 Dec — "I also would like to see basic charts in app. do research and tell me options", followed by a
round of questions on chart engines and data sources; 19-20 Dec — "ok. let's build with rest-first. no BQ fallback …
if token not available then its blank", and running P&L on the positions screen. He also asked, hypothetically, what
opening the app to other users with their own broker would involve.

**Decided (owner):**
- Charts read Upstox REST alone: no warehouse fallback, no local candle store, and a blank chart with a reason when
  the token is missing.
- Frames are 5m, 15m, **75m** (his correction: it divides the 09:15-15:30 session evenly), daily and weekly; candles
  are never built from ticks — "so we don't use ticks. that's settled."
- A native Dart port of Lightweight Charts (`swm_chart`) rather than the TradingView webview.
- The chart opens from the watchlist symbol, an open position card and a closed trade card; a watchlist row tap stops
  opening the order sheet, B and S do.
- Running P&L on open positions shown gross, with per-portfolio totals in the header; Closed groups folded on load
  showing net.
- Custom watchlists are not being built: "I am good with 4 watchlists … if I need in future, will tell you".
- Chart refresh stays at 30 s. The faster mark-driven route was offered, with its costs, and deferred until a live
  session shows whether 30 s is too slow.

**Research (13-19 Dec, no code):** chart engines compared (fl_chart, candlesticks, syncfusion, trading_view_flutter,
trading_chart_flutter, swm_chart) and both data sources measured from the VM — the warehouse's partitioned tables
answer in 590-1,167 ms per 40-710 MB scan, the broker in 165-365 ms for the same windows, and only the broker has the
running session's bars. Also mapped what a multi-user, bring-your-own-broker version would need (feed licensing,
per-user tokens, one database per user); no plan to build it.

**Built, backend (deployed 19 Dec 23:29 and 20 Dec 08:30):**
- `engine/risk.py`: `pnl_gross`, `pnl_pct`, `cost_basis`, `unrealised_gross` — all null without a mark, so an
  unmarked position is unvalued rather than valued at cost.
- `feed/upstox_candles.py` (new) behind `GET /candles/{key}`: interval, bars, before, fresh; historical and intraday
  rows merged by timestamp; per-interval range caps; the IST offset and the live-mark fold in one place. A 20 s
  in-process cache in front, skipped by `fresh`.
- The day interval has to read the intraday endpoint as well: the historical endpoint serves finished days only, so
  the newest daily bar would otherwise be yesterday's. Confirmed by probe before the code was written.

**Built, app (APK 20 Dec 08:34):**
- Positions: a running-P&L line with the percentage on cost basis, gross totals in the portfolio headers, tap-to-fold
  groups, the Closed tab grouped by portfolio and folded on load with net totals, and a 15 s re-price timer that runs
  only while the Open tab is visible. Every field the old closed card showed is kept.
- Charts: `chart_page.dart` (frames, paging, refresh, empty states) and `price_chart.dart`, the single file that knows
  the chart package. The engine formats every timestamp as UTC, so bars are shifted by the IST offset on the way in —
  before that fix a 15:25 bar read 09:55.
- Paging loads one earlier window per left-edge hit. A frame sized to exactly one screenful made the first render fire
  that request, so every frame now loads about 1.5 screens.
- The refresh timer is gated to weekdays 09:15-15:35 IST; before that it polled a closed market all night.

**Verified on the phone (20 Dec, market shut):** five frames draw candles and volume; paging back produced one earlier
window per edge hit (14 → 8 → 2 Dec) with no burst; axis labels read exchange time; exactly one candle request per
chart open; the chart's last price matches that symbol's mark on the Positions card; tapping the selected frame logs
`fresh=true`; no requests at all with the market shut. Earlier in the session, a probe against a past session showed
the 75-minute bars start at 09:15, since bucket alignment is not in the API docs.

**Left open:** today's daily candle and the forming bar moving are unproven until a live session — implemented and
unit-tested, not yet seen on a trading day. The recording cap is at 2.9 GB of 3 GB, so its first prune is due.

**Branding and a header fix (20 Dec, same session):**
- The owner supplied the logo with its background removed. Everything the app shows is now generated from that one
  file: launcher mipmaps at five densities, an adaptive icon, the Android 12+ splash and a notification icon. The
  source sits in the gitignored `Screenshots/`, so the generated resources in `android/app/src/main/res` are the
  only copies in the repo.
- Mark sizing was settled by looking at the real drawer, not by maths alone: 54% read small beside TradingView and
  Binance, 70% put the diamond's tips on the squircle edge. 57% is what shipped, with 46% on the splash.
- The launch screen went white at the owner's request (black was tried first and rejected). Colour is declared three
  times - the pre-12 window drawable, `values-v31`, and `NormalTheme` - or there is a flash between splash and the
  first Flutter frame. `android:postSplashScreenTheme` is not a platform attribute and fails resource linking.
- The notification icon cannot be cut from the artwork: thresholded, a two-tone render becomes a white blob at
  24 dp. It is a drawn double-diamond outline, wired into `push.dart`, which until now fell back to the launcher art.
- The app's UI accent stays teal; the owner declined re-seeding it to the logo's blue.
- Watchlist header: the reorder and add buttons dropped from 48 dp to 32 dp so the four names get the width. 32 dp is
  the tap-target floor, so further squeezing would mean moving them out of the row instead.

**Tests at close:** backend 457 pass, Flutter 25 pass, `flutter analyze` clean. Commits `d8ca381` (P&L fields), `97b04a5` (charts),
the branding commit and the header tweak, pushed to `main`.

---

## Paper-trading session, 9-12 Dec 2026 (Chat 16: trailing stop, the portfolio-screen 500, four screen fixes, BE search, instrument-master refresh, 2027 calendar)

**Asked for:** 9 Dec — "only major development remaining is trailing stop loss, shall we go with it now?"; 10 Dec —
the app showed no portfolio and no positions, then four enhancements, then why a symbol was not searchable;
11-12 Dec — the monthly instrument-master refresh and the 2027 holiday list.

**Decided (owner, before the code where it mattered):** the trailing gap is in **rupees per share** (no
percentage form); the high-water mark **carries across the session close**; the **buy sheet may carry a trailing
bracket** but it must not be active before the buy fills — settled by anchoring to the first fill, not the limit.
On 10 Dec: the T2T tag is a warning only and the paper rules stay series-blind. On 12 Dec: keep the swapfile;
deploy the tentative 2027 calendar; live orders remain out of scope.

**Trailing stop (built 9 Dec, deployed 07:15:54 IST, phone 07:18):**
- `TRAILING_GAP` is a fourth stop rule: trigger = highest LTP since armed − gap, checked on every quote like
  Instant, up only. `trigger_price` keeps holding the live stop, so the fired path, alerts, the thin-book retry
  and every screen are unchanged. New columns `trail_gap`, `hwm_price`.
- The high is stored on the order, so a restart and the session close do not reset the trail. No audit row per
  trail move (a fast market would flood it); the fired `SL_TRIGGERED` row records the final high and gap.
- Validation skips "first stop below average cost" for a derived trigger, refuses without a live price to anchor
  to, and refuses a gap at or above the anchor. Edits re-derive from the stored high, keep the gap on a
  quantity-only edit, refuse a gap that would fire at once, and clear gap and high when the rule changes.
- Buy sheet: a trailing bracket is a `pending_stops` row with a gap and no trigger; `apply_snapshot` passes the
  arming fill price and the stop opens at `fill − gap`.
- Migration `store._migrate_trailing_stops` rebuilds `orders` and `pending_stops` the safe way (create `_new`,
  copy, drop, rename the new table in), recreates the indexes and checks foreign keys.
- App: Trail chip with a gap field, `Trail 10 @ 1440` on the stop chip, `Stop ₹… · Trail ₹…` in Orders,
  "Trailing gap" in the protection dialog, fixed/trailing switch on the buy sheet, risk line reads the gap.
- Deploy: five files proved identical to the deployed commit, installed as `.new` with a compile step, the
  migration dry-run on a consistent copy of the live database first, then `systemctl restart leap`. Live backup
  `data/backup/paper-before-trailing-20261209-0715.db`; replaced files kept as `<file>.pre-trailing-20261209`.
  The migration rehearsal script is `scripts/migrate_copy_check.py` (rows identical, CHECKs widened, FKs clean).

**The whole portfolio screen went blank (fixed and deployed 10 Dec, 22:36 IST):** a pending trailing stop carries
no trigger price until its fill, and `risk._current_stop` still converted that column to `Decimal` — so
`/portfolios/{id}/readout` and `/summary` answered 500 for every portfolio holding any trade. A trade whose buy
had not filled yet, carrying a trailing bracket, was enough. The readout now reports a stop with no price as
exactly that (`stop` and `planned_risk` None, no open risk added). Lesson: a nullable column added for a new rule
must be audited at every read site, and a text-to-Decimal conversion is the usual crash point.

**Four screen fixes (deployed 10 Dec, 22:58, phone 23:00):**
- The order sheet's share of the portfolio is measured against **total funds (equity: cash plus marked
  positions)**, the same base as the 1%/5% risk rules — against free cash one order read as a huge "used" slice.
- `GET /alerts` attaches `symbol` to every row of all six lists (two batched lookups), so the screen shows
  symbols instead of trade ids; the app falls back to the instrument key.
- The trade log shows dates and sorts newest first: open rows `entered <date>`, closed rows `exited <date>`;
  All/Open/Closed sort descending on exit date when present, else entry date (undated ideas last).
- The watchlist tab survives leaving the screen (process-level `kLastWatchIndex`); a cold start still opens the
  first list, because the shell rebuilds the page on every tab change.

**BE (trade-for-trade) symbols are searchable (10-11 Dec):** the master had a symbol in the BE series and the
search kept only `instrument_type == "EQ"`, so the add box said "no NSE equity matches". The master now reads
EQ + BE, results carry `t2t: true`, the add box tags them `T2T`, and the key is still resolved from the ISIN.
Owner's decision: tag only, no rule change.

**Instrument master refresh (built and run 11 Dec):** `scripts/refresh_instrument_master.py` downloads Upstox's
`NSE.json.gz`, verifies it (≥50k rows, ≥2,000 equity symbols, no more than a fifth lost against the current
file), swaps atomically and keeps `.prev`; any failure is a no-op that exits 1. `api._master()` reloads on the
file's mtime+size, so a refresh needs no restart — proven live by swapping the old file back at the same path.
Cron `0 8 10 * *` in `pareshnagore`'s crontab (10th, 08:00 IST, pre-market), log `~/leap/ops/master_refresh.log`.
The first run moved symbols in both directions between EQ and BE, which is exactly why the job exists: a stale
dump silently mislabels a stock instead of erroring.

**Swapfile review (12 Dec):** 3,340 memlog samples over 11 days — swap took 3.30 GB out / 2.02 GB in, but the
measured cost to the app was nil: `/portfolios/{id}/readout` 353 ms with 160 MB of API pages in swap vs 342 ms
after they came home, everything else 4-5 ms either way, and 0.01% of time in memory stalls over 8 days. The
resident need is ~65 MB, so the pages in swap were cold, not working set. Owner's decision: keep the swapfile as
a spike buffer; `vm.swappiness` stays at 10.

**2027 holiday calendar (12 Dec):** no NSE circular exists yet, so `market_hours.py` gained
`HOLIDAYS_2027_TENTATIVE` — ten weekday closures built from published tentative lists, cross-checked against four
other sources. The source article omitted Dr Ambedkar Jayanti (14 Apr, Wednesday), which every other list and
NSE's own 2026 calendar carry; Holi is flagged (22 vs 23 Mar, 22 taken because NSE used the Holika Dahan day in
2026). Weekend dates need no entry. Deployed so the year does not start calendar-less, which would make
`is_trading_day` raise and silently skip the feed, the 15:20 reminder and EOD.

**Verified:** backend **436 pass** (trailing-stop suite, alert symbols, BE search and flagging, master reload,
three 2027 calendar cases), Flutter 24 pass, `flutter analyze` clean. Files deployed in this chat: five on 9 Dec,
`risk.py` on 10 Dec, `api.py` on 10 and 11 Dec, `market_hours.py` on 12 Dec. Backups sit beside each on the VM.

**Open:** a `TRAILING_GAP` stop has never fired against the live feed, and a `WAITING_TRIGGER` buy has never
converted live (both unit-tested). The 2027 list is tentative until the NSE circular appears, then diff and
adjust. Recording cap check after 25 Dec. The 15:25 intraday probe stays parked.

---

## Paper-trading session, 7-8 Dec 2026 (Chat 15: simplification pass, live-order truth, symbol search, risk line, 15:20 reminder)

**Asked for:** "can we simplify codebase keeping whole functionality as is", then a run of fixes and two new
behaviours. Deployed to the VM and installed on the phone as `6d20374`.

**Simplification (behaviour unchanged, suite green at every step):**
- Schema creation, the 8 migrations, the charges backfill and the WAL pragma run once per process and path
  instead of on every open (`store._schema_ready`, `reset_schema_cache()`); open 4.1 ms -> 1.3 ms. Three
  tests manufacture a legacy database behind the cache's back and now reset it.
- `_db()` contextmanager across the handlers; `api.py` 1434 -> 1358 lines. `WATCHLIST_NAMES = PORTFOLIOS`,
  watchlist names read once per poll, quotes reused instead of fetched twice. `ledger._replay` is the one
  moving-average replay. Flutter: dead screens/widgets deleted (`screens.dart` 430 -> 106 lines), private
  money formatters replaced by `format.price()`. Test fixtures consolidated in `conftest.py`. Net -383 lines.

**Bugs found and fixed:**
- 16:30 EOD captured its instrument list at startup, so a symbol added during the day was never collected.
- The "stop would fire at once" gate lived on `POST /trades/{id}/stops` only; buy-with-stop, PATCH on an SL
  and the app's sell edit all bypassed it. Now one `sell_legs.check_not_breached` with the trade's last price.
- `market_hours` day walk had forward/backward strictness inverted.
- DP charge rows named the instrument key instead of the symbol; `compute()` takes a label and a one-time
  `dp_basis_symbol` backfill rewrote history (live rows read `ANANTRAJ`).
- "Open" meant `status != CLOSED`, so a cancelled idea with no fills sat in Open for ever (`tr_1ac96a03`,
  ETERNAL). `GET /trades` now returns `has_live_order`; Open = `open_qty > 0 or has_live_order`, and the row
  reads "no live order: nothing filled, nothing working". Stored status left alone.

**Built:**
- `GET /instruments/search?q=` (symbol prefix first, then name; 5 hits) and a 250 ms type-ahead add box with
  tap-to-add. The suggestion list scrolls under the fixed box; it overflowed 18 px with the keyboard up.
- Trade log portfolio dropdown became a segmented control matching All/Open/Closed; then all three rows of
  four portfolio names were sized to fit one line (12 pt, tight padding) on watchlist, trade log, order sheet.
- Trade log keeps its controls above the list, so an empty state reads where the trades would be.
- Buy sheet: `Risk to stop Rs X . Y% of <portfolio> equity`, `1% cap ~ N shares` when the size breaks the
  rule, `Portfolio risk after this X%` when aggregate open risk would pass 5%. Equity is the base, charges
  excluded, readout publishes `risk_pct_per_trade`. Later that day the owner removed "(warn at 5%)".
- 15:20 IST reminder every trading day: push `Volume scan` / "Check Volume Scan in Chartink", from a
  scheduler in the API process, keyed `SCAN:<date>`, silent on weekends and holidays, and it logs + skips a
  year with no calendar instead of raising.

**Decisions (owner, 8 Dec):** the 16:30 day summary stays silent on days with no fills, charges or open
positions (no heartbeat); the reminder lives in the API process and fires every trading day; risk is based on
portfolio equity, worded "risk to stop", charges excluded; the conditional lines ship now. The 2027 holiday
calendar is still due before year-end, understood.

**Verified:** backend 402 pass (388 before), Flutter 21 pass, analyze clean. Live on the VM: 8 Dec feed
09:15:02.9 -> 15:30:00.6 with 150,071 frames and the last exchange packet at 15:29:59.688 (no freeze in
15:20-15:30); EOD collected all 25 watchlist instruments at 16:30; the 7 Dec day summary was delivered, the
8 Dec one withheld for lack of activity. Risk line, tabs, type-ahead and the empty state were each checked on
the phone by screenshot.

**Open:** the owner did not get to run the live-market checklist (office work), so no live fills, stops or
triggers were exercised this session; the 15:20 reminder's first real delivery lands on 9 Dec; the 2027
holiday calendar; a per-window intraday probe at 15:25 was offered but not built. A white sliver on the left
edge of every screen was identified as the phone's Edge Panel handle, not the app.

---

## Paper-trading session, 6 Dec 2026 (Chat 14: alert gaps on the order path, exit-all gate, stop sizing, legacy stop row)

Owner picked items 2, 3, 4, 5 and 12 from the 4 Dec to-do. All five are built and tested on the PC. **Not deployed** (owner: deploy later).

**Built (backend):**
- Matcher alerting: `match_instrument` applies each active order in its own try/except. A failure is recorded per order (instrument, error, count, first and last time) and the remaining orders still match that snapshot. `GET /alerts` returns `matcher_failures`; an entry clears on that order's next successful snapshot, and any entry whose order is no longer active is dropped. The first failure per order writes one `MATCH_FAILED` audit row: durable evidence, without a row per failing tick.
- Exit All Now: refuses on a stale feed (`409 FEED_STALE`) and cancels nothing — the same gate market buy uses.
- Multi-fill stops: new `orders.qty_follows_fill` column, added by an idempotent `ALTER TABLE` migration. A stop armed from a pending stop, or set without a quantity, follows later buy fills of the same entry (`STOP_RESIZED`). A quantity the user set or edited pins the stop, so a deliberate partial stop is never resized. Growth applies only while the stop is WAITING_TRIGGER, never to a fired stop that is retrying on thin books.
- Expired exits: `GET /alerts` returns `expired_exits` — a DAY sell that expired at the latest 15:30 cutoff while shares are still open and nothing protects them. `origin` is NEXT_SESSION_EXIT or DAY_SELL, and `unfilled_qty` is included. Owner's rule: today's expiries only. The list empties at the next trading day's cutoff, and sooner if the position is closed or protected.
- Feed gap: the cached last book is dropped on a reconnect and when a new token starts, so depth from before an outage can never fill an exit. Per-instrument book age is deliberately not gated: a quiet symbol holds an old book while the feed is alive, and gating it would refuse normal exits.

**Decided (owner, 6 Dec):**
- The expired-exit alert, and alerts generally, reach him in the app; the push build is FCM (to-do item 13), not a cron job or Telegram. Until FCM exists the alerts are API and in-app only.
- Legacy stop rows: the single active `stop_rules` row (`sr_4a71db73`, trade `tr_e74c5593`) sat on a CLOSED trade with no shares, and no runtime code reads `stop_rules` any more (only the already-gated one-time migration). No SL order was needed; the row was retired with `superseded_by=RETIRED_CLOSED_TRADE` and an audit row. Backup: `data/backup/paper-before-stop-rule-retire-20261206-053820.db`.
- `docs/to-do.md` was a temporary working file; STATUS and this log are the record.

**Tests:** backend 348 pass on the PC (330 before). 18 new tests in `tests/test_ops_alerts.py` and `tests/test_trade_reads.py`; Flutter 17 pass, `flutter analyze` clean.

**Batch B (same session):**
- `GET /orders` and `GET /trades/{id}` carry `stop`: an active stop-loss, or one set before the entry fills.
- The order-edit sheet of an unfilled buy shows a Protection card (rule, price, state) and can set or change
  the stop through the existing stops route, using the order's limit or trigger price as the planned entry.
- The portfolio readout carries `realised_gross`; Analytics shows it per portfolio.
- APK rebuilt and installed 6 Dec 06:31 (`adb install -r`, same package). Phone checks of the protection card,
  Alerts, Journal and Analytics still to do.

**Volume portfolio (same session):**
- Fourth portfolio `Volume` (5,00,000) and a fourth watchlist of the same name, both created at startup; app tabs and the Journal dropdown carry it.
- `portfolios.max_positions` (nullable, ALTER migration). Volume = 5, others NULL. Slots = a held position or a working buy; an abandoned trade does not count and an exit frees the slot.
- `POST /trades` refuses the sixth new position in Volume; the order sheet shows `Slots 3 of 5` and disables a new-position buy when full.
- No quantity prefill and no 1% sizing for this portfolio (owner): he types the qty and the funds line blocks an unfunded order. No volume data in the app; Chartink stays the scanner.
- `_watchlist_keys()` now subscribes instruments with a held position too, so a symbol removed from every list keeps its mark after a backend restart. The Anantraj mark survived only because the backend itself had not been restarted.
- Tests: 9 new in `tests/test_volume_portfolio.py`; backend 357 pass.
- User-created custom watchlists were designed and parked: recorded in STATUS as a pending item.

**Open:**
- Deployed 6 Dec 10:05 IST (backend) and APK 10:15 (fourth install of the day; the Portfolios and Positions pages had a hardcoded three names and now list every portfolio). Live checks: Volume portfolio ₹5,00,000 with `max_positions` 5, Volume watchlist present, readout `slots 0 of 5`, migration clean.
- Pushed to origin/main: `708c26f` backend, `217fd62` app, `5fa6c3e` docs. `docs/to-do.md` left untracked (temporary working file).
- Not opened on the phone yet, so the portfolio card, fourth tab, slot line and the disabled-when-full state are unverified on screen.

**Push notifications (6 Dec 2026):**
- Reused the Sirious Firebase project `sirious-2026` (leap is a second Android app in it): no new project, no billing, no key file. Granted the VM service account `roles/firebasecloudmessaging.admin` on that project; the access token comes from the instance metadata server, so the transport is stdlib only (no firebase-admin).
- Outbox pattern: a fill writes its push event in the same transaction, a sender thread drains it every 5 s. `dedupe_key` UNIQUE → one push per event, ever. An unregistered token gets marked dead; three failed attempts and the event is parked.
- Watcher every 20 s emits: no stop on a held position (session), stop fired but unfilled, daily stop awaiting the close, partly-filled exit, rejected order, matcher failure; and the 15:30 exit expiry after the close. The 16:30 EOD scheduler adds the day summary (fills, charges, open and unprotected counts — no price invented after the close).
- Tap opens the Alerts screen (`route=alerts`).
- App: firebase_core + firebase_messaging, google-services.json, POST_NOTIFICATIONS, token posted to `POST /push/token` on launch and on refresh.
- Tests: 12 new in `tests/test_push.py`; backend 388 pass.
- Deployed 15:58 with `LEAP_FCM_PROJECT=sirious-2026` as a systemd drop-in; the phone registered (tokens: 1) and `POST /push/test` answered `delivered: true`. APK installed 16:00.
- Build gotcha: AGP 9.1 + firebase_core fails with "Could not close incremental caches ... compileDebugKotlin"; `kotlin.incremental=false` in `android/gradle.properties` fixes it (costs build time only).
- Second build gotcha: flutter_local_notifications needs `compileSdk = 37` and core library desugaring (`desugar_jdk_libs 2.1.5`) in `android/app/build.gradle.kts`.
- Foreground fix: Android shows nothing when the message arrives with the app on screen, so the app posts it itself through flutter_local_notifications on the `leap_alerts` channel, which it creates at startup. Confirmed in the shade for both foreground and background delivery.
- Open: the first live event waits for Monday's session.
- Charges and the net figures: not opened on the phone either, so the net portfolio cards, the Trade log filters, the Ledger screen and the alert badge are unverified on screen.

**Charges and the cash ledger (6 Dec 2026):**
- Charges are events: a `charges` table, one row per component per fill; `portfolio_cash` subtracts them, so every figure is net. Rates in one dict: `app/engine/charges.py` (Upstox equity, NSE).
- Delivery vs intraday per share by FIFO on the IST date. A buy fill pays brokerage, exchange, SEBI and GST at once; STT and stamp settle on the sell that consumes the shares, so no row is ever revised. An open position's unpaid STT/stamp is reported as `charges_pending`.
- Both Upstox tables reproduced exactly in tests: delivery ₹286.51 and intraday ₹83.58 on a ₹1,00,000 round trip.
- `GET /ledger` (capital, fills, charge rows, running balance); per-trade `charges`/`realised_net`; readout and summary net figures; `charges` on `/portfolios`.
- Screens: Analytics deleted; Journal → Trade log (All/Open/Closed, gross + charges + net); new Ledger screen with the charge breakup; Alerts renders every API list; badge on the avatar; Positions unchanged, net on closed cards; `lib/format.dart` for whole-rupee capital and 2-dp prices.
- Tests: 376 backend (13 + 6 new), 21 Flutter. Four old gross-cash assertions in `test_api.py`/`test_ledger.py` became net-of-charges; a future test asserting cash from notional alone will fail for the right reason.
- Deployed 15:05 with the online DB backup at `data/backup/paper-before-charges-20261206.db`. Backfill: 132 rows, ₹685.12 (Momentum 268.97, Value 251.85, Swing 164.30, Volume 0). Momentum realised −132.55 gross → −401.52 net. APK installed 15:10.
- Watch out: brokerage is flat ₹20 both sides; Upstox's "₹20 or 0.1%, lower" differs only below ₹20,000 order value.
- Side hooks (trigger, candle, stop) still log failures only. The trigger-hook alert belongs to the alert batch.
- Rest of the list: trailing stop 1%, FCM push, custom watchlists (design agreed).

## Paper-trading session, 5 Dec 2026 (algo HTTP retry and timeouts; 4 Dec EOD check)

**4 Dec EOD and minute runs (checked, 4 Dec logs only):**
- EOD equity used the new batching: 25 batches, all loaded, `completed` line present. 703 instruments with no candles, the same known set as earlier. 0 HTTP 429, 0 HTTP 5xx, 0 exceptions.
- Minute job: index and equity both completed. 0 HTTP 429, 0 other error codes, 0 `Error in` lines.
- Start of the 4 Dec EOD was 17:35:01 (cron). Its end is not recorded in the log, so its duration is unknown. The new `RUN SUMMARY` line records it from now on.
- Leap's own 16:30 EOD on 4 Dec ran and saved 21 of 21 instruments.

**5 Dec EOD (Saturday) hung and was stopped:**
- The job made Upstox calls for every instrument and got no candles. The intraday endpoint returns nothing on a non-trading day.
- It then stalled on one socket for about 25 minutes with no output. The job had no request timeout. Stopped with SIGTERM at 18:03. No rows were written for 5 Dec.

**Changes (algo's project, deployed to the VM 18:03):**
- New `ingestion/http_retry.py`: retries 429 and 5xx with backoff (2, 4, 8, 16 s), honours Retry-After (max 60 s), never retries 400. Offline tests cover the cases (`test_http_retry.py`, all pass).
- `eod_equity.py` and `minute_ohlc_job.py` call through the retry helper with a 5 s connect and 20 s read timeout. Each run ends with one `RUN SUMMARY` line.
- One real call on the VM through the new path returned without error. Backups: `~/eod_equity.pre-retry-20261205.py`, `~/minute_ohlc_job.pre-retry-20261205.py`.

**Not done:**
- No change to cron. Weekend runs still happen. Open decision for algo's owner: skip non-trading days.
- The new retry path has not yet run on a trading day. The first real check is the Monday 6 Dec 17:35 EOD run.

## Paper-trading session, 4 Dec 2026 (Chat 12: VM ops, algo EOD batching, avg fill price on backend)

Owner asked for VM health checks, removal of the algo watchdog, a reboot test, EOD batching and a shorter sleep, and the average fill price moved to the backend.

**VM health and algo jobs (checked 4 Dec):**
- 3 Dec algo jobs: index EOD 2 min, equity EOD about 75 min (679 instruments with no candles; owner chose to ignore), minute job about 19 min. Minute job coverage 709 instruments (495 equity + 214 index), 265,875 rows.
- Swap and RAM: 3 Dec peak demand was RAM plus swap near 950 MB of 958 MB. Owner approved `vm.swappiness` 60 to 10, persisted in `/etc/sysctl.d/99-leap-swappiness.conf`. Swapfile kept as a spike buffer; removal to be reviewed after about 11 Dec.
- Midnight spike (2 to 3 Dec, about 320 MB process): owner's explanation is the old 5-hour minute job. Closed, not verified.
- Feed: 5 upstream websocket drops on 3 Dec. Each reconnected after 1 s and frames resumed. Missing frames during the drop are expected. Nothing to act on.

**Watchdog removed (owner's decision):**
- Algo's crontab had `*/10 ... || sleep 30 && ... || sudo reboot`. It rebooted the VM on 5, 6, 13, 17 and 18 Nov, each 30 to 46 s after a cron tick. The line was not in any file this project wrote; its author is unknown. Backup: `~/crontab.bak-20261204-pre-watchdog` on the VM.

**VM reboot test (owner's go-ahead, 13:08 IST):**
- Reboot at 13:08:47, back at 13:10:13 (about 90 s). `leap`, `upstox-webhook`, `tailscaled`, `cron` and `leap-memlog.timer` came up active and enabled. Feed live, swappiness 10 persisted, memory logger writing again. Reboot survival of `leap` is verified.

**EOD equity batching (algo's job):**
- Owner approved batching only, no instrument filtering. `eod_equity.py` now fetches and loads in batches of 250, as `minute_ohlc_job.py` does. Previous version kept as `eod_equity_v1.py`. Deployed 13:07 IST.
- Sleep stays at 0.5 s. Upstox documents 500 requests a minute. The minute job logged 10 HTTP 429 errors in one run, so a shorter sleep needs a test first.

**Average fill price on the backend (owner's decision on item 9):**
- `avg_fill_price` on each order in `GET /orders` and `GET /orders/{id}`, computed on read from `executions`, no stored column. Quantity-weighted, `Decimal`, 2 decimals, half-up, as a string. Partial fills use the quantity filled so far. Null when unfilled.
- The list endpoint fetches fills in one query for all its orders. The app's per-order detail loop and its local average are removed.
- Tests: 7 new backend tests; backend suite 330 pass on the PC. Flutter 16 pass, analyze clean.
- Deployed 14:27 IST: `api.py` on the VM (backup `~/api.py.pre-avgfill-20261204`), `leap` restarted before the 16:30 EOD run. APK installed on the phone 14:29. Owner confirmed filled cards show a price. Price values not yet checked; any bug to be raised separately.
- Not committed. The VM copy is from the PC working tree.

**Checked and corrected:**
- A restart on a trading day does not skip the 16:30 run if it happens before 16:30. The scheduler waits for the next 16:30 on a trading day. My earlier note said otherwise; corrected in STATUS.md.

**Left open:**
- Pushed to origin/main (`7b92222`) and committed as three commits: `ebcf099` backend, `7b29ab6` app, `7b92222` docs.
- Hindsight (4 Dec): three decisions saved (watchdog removal, avg-fill on read, EOD batching and sleep). The 23 Nov restart plan was retired. The daemon needed a restart under the openai<3 pin; the log showed the failed start and the working one.
- Test-trade cleanup: 5 PENDING test trades (no executions) deleted from the VM DB, backup taken first.
- Recording cap (3 GB) check after 25 Dec. Swapfile removal review about 11 Dec.
- Phase 2 and open items are in the Chat 12 next-steps list; the owner will decide order later.


## Paper-trading session, 1–3 Dec 2026 (Chat 11: VM goes live, trigger fix, Nifty 500 equity batching)

**Leap on the VM (1 Dec):**
- Backend moved to the VM as the live service. `leap` unit installed and enabled, bound to `100.80.104.20:8000` (Tailscale only), `LEAP_TOKEN_FILE` set to algo's token file. Started 06:44 IST. Live data copied from the PC with the service stopped (sha256 checked): `paper.db`, `eod.db`, watchlists. The VM's earlier empty DB is in `data/backup/`. The PC backend is not used; the VM is the only writer.
- Phone APK rebuilt with `LEAP_API=http://100.80.104.20:8000` and installed 06:46 IST. Phone Tailscale must be on to reach the VM.
- Token: read from algo's token file, with a 60 s watcher. A Session-tab paste is overwritten by the file within 60 s, so use one source only.
- Memory logger: `leap-memlog.timer` writes `~/leap/ops/memlog.csv` every 5 min (installed 07:21 IST).
- Memory findings: 958 MB RAM. At 07:05, 1 GB swapfile had about 120 MB used. By the evening, leap's idle pages were swapped out (about 170 MB in swap, 14 MB resident), so each request pulled pages back in. That is the likely cause of the slow app. Swap-out pages: 154,802 at 07:21 to 222,521 at 19:35.
- Algo's `minute_ohlc_job.py` was still running after 67 min on the evening of 1 Dec at 83% CPU. Algo's owner decided on it later.

**Orders page, filled cards (1 Dec, app only):**
- The Filled status chip became the average fill price, computed in the app from `GET /orders/{id}` executions (quantity-weighted). Later moved to the backend on 4 Dec (see Chat 12).
- Limit price is no longer used as the fill price; it is not the price the order filled at.

**Trigger fix (found 1 Dec, applied 2 Dec):**
- `activate_triggers` assumed every WAITING_TRIGGER order was a BUY LIMIT. A waiting SELL stop-loss (limit NULL) raised `Decimal(None)` on every tick at or above its trigger, and the loop stopped at the first error. That produced 3,032 `trigger hook failed` errors from 14:29 on 1 Dec. No BUY trigger shared an instrument with a waiting SELL stop, so no order was skipped.
- Fixed 2 Dec: only BUY LIMIT triggers are activated. Regression test `test_waiting_sell_stop_does_not_block_buy_triggers` failed before the fix, passed after. Commit `a5c6846`, pushed. Backend 323 pass locally and on the VM. `leap` restarted 08:19 IST on 2 Dec.
- 2 Dec evening: 0 `trigger hook failed` lines in the journal.

**Swappiness (explored 2 Dec, applied 4 Dec):**
- Owner ruled out a RAM upgrade. Swappiness was 60; lowered to 10 on 4 Dec (persisted). Outcome in Chat 12.

**Algo equity universe (3 Dec, algo's project, reviewed by owner):**
- Replaced algo's equity step with the Nifty 500 list (495 of 501 names map to NSE_EQ), in batches of 250, one append-load each. Index step unchanged (one batch of 214). Saved list in `~/algo/data/reference/`; old job kept as `minute_ohlc_job_v1.py`.
- Coverage: 1 Dec, 170 of 495 wrote candles (about 34%; large caps failed every run). 3 Dec 12:12 read-only probe, 495 of 495 returned candles. 3 Dec live equity-only run at 12:22 to 12:37: 94,969 rows, 0 duplicates, 0 `Error in` lines, 852 s. Cause of the 1 Dec failures not confirmed; working hypothesis is one 6,000-instrument run that hit Upstox errors. One good day is not proof.
- Rerun safety: the job deletes the day's rows for those 495 instruments before the first batch. The index step has no such delete, so an index rerun on the same day duplicates index rows.
- 3 Dec 18:50 full-day run: 80,250 index and 185,625 equity rows (see Chat 12 for the check and the 0 `Error in` lines).

**Feed and recording (1 to 3 Dec):**
- Memory housekeeping (Hindsight): 23 Nov, 27 stale or duplicate facts invalidated after a Straitly key failure blocked retains. 1 Dec, about 20 stale leap entries invalidated and verified by GET; current-state entries kept.
- Feed ran to the 15:29 close on 1 Dec: 129,626 frames, 168 MB recording. Recording cap 3 GB; at about 170 MB per session day it is reached in about 17 sessions. Cap check deferred to after 25 Dec.

**Left open at end of 3 Dec:**
- Swapfile removal decision (see Chat 12).
- Algo's `sudo reboot` watchdog line (removed 4 Dec, Chat 12).

## Paper-trading session, 30 Nov 2026 (Chat 10: VM backend setup, token from algo's file)

Paresh asked me to set up the backend on the VM (`vmi`) so it runs without his PC, and to keep the
local backend running for the 1 Dec market session. He said to park any blocked step and not touch
algo's project, cron, or VM shutdown.

**Built and pushed (commit `f802558`):**
- `backend/app/feed/token_source.py`: reads algo's `upstox_access_token.json`. Refuses a missing,
  malformed, or expiring token (under 10 minutes left, same margin as algo).
- `backend/app/api.py`: `_apply_token` is shared by `POST /session/token` and the file watcher.
  The watcher polls every 60 s and only runs when `LEAP_TOKEN_FILE` is set. Unset (PC default),
  behaviour is unchanged.
- Tests: 10 token-file cases and 2 watcher cases. Backend total 322 pass.

**Done on the VM:**
- Pulled `f802558` into `~/leap-src` and copied `backend/` to `~/leap/`. Tests: 322 pass, exit 0.
- Verified the token file is readable by `pareshnagore`. Its timestamp is 29 Nov, so it is probably
  expired until Paresh approves a new token. The watcher waits for a valid one.

**Not done (parked):**
- The systemd unit for leap was prepared and copied, but the install command timed out with no
  approval, so nothing was installed. Unit: `WorkingDirectory=~/leap/backend`,
  `LEAP_TOKEN_FILE` set, `--host 100.80.104.20 --port 8000` (Tailscale only, no public bind),
  `Restart=always`. Next: install it, start it, and check `/feed/status`.
- Feed auto-start on the VM is therefore not live yet. (Resolved 1 Dec: unit installed, see Chat 11.)

**Local:**
- The local backend was not running. Started it in the background on `0.0.0.0:8000` (HTTP 200).
  Not restarted during a session, so no token was cleared. It has no token yet.

**Left open:**
- Install and start the VM systemd unit (needs Paresh's approval).
- On the VM, confirm the Upstox token is refreshed by algo's approval before 09:15 IST.
- Open decision for later: whether the PC should also use token-from-file. For now the PC keeps the Session-tab paste.

## Paper-trading session, 27–28 Nov 2026 (P&L fix, buy edits, market buy, Positions Open/Closed, price rule)

Paresh asked to close four open investigations, fix the realised-P&L and closed-trade bugs, build buy order edits and market buy, then split Positions into Open and Closed. He ruled out re-raising the 2027 holiday calendar.

**Fixed:**
- 27 Nov: trade status and realised P&L were never written, so every trade stayed PENDING with realised 0. Fix: the trade row is rewritten from executions after each fill (`store.sync_trade`), with a one-time repair at startup. Backup `data/backup/paper-before-pnl-fix-20261127-074512.db`.
- 27 Nov: average cost used all buys. Changed to the moving average (`ledger.trade_book`), correct after a partial sell and re-entry.

**Built on 27 Nov:**
- Buy edit: LIMIT and TRIGGER can switch, and the trigger price can change. Cash check runs in the same transaction. Side stays fixed; a side change is cancel and place.
- Market buy: matched once against the last fresh book. Refused on stale feed, no book, no ask depth, or insufficient cash. Unfilled remainder cancelled. Protection set after the fill.
- Flutter: market buy offered; edit sends kind and trigger; waiting trigger buys are editable.
- Positions page: Open (default) and Closed tabs. Closed lists trades across portfolios, newest exit first, with exit date, portfolio, exit method (Stop hit or Manual exit), holding period and realised P&L. `GET /trades` carries status, symbol, realised P&L, times and exit method.

**Built on 28 Nov:**
- Price rule, one source for Watchlist and Positions: a price is shown when its trade is within 60 s (feed tick, then REST quote). Otherwise the most recent trade on record is shown, so Thursday's last trade shows through Friday, Saturday, Sunday and Monday until Tuesday's first trade. The UI shows only the price. Code `backend/app/feed/prices.py`.
- Mid-session subscription: a watchlist symbol, trade or order subscribes on the live feed at once. Before this, a new symbol needed a backend restart. This is the cause behind the 23 Nov ABFRL miss.
- Navigation: bottom bar Watchlist, Orders, Positions, Portfolios; profile avatar (top-left) opens Journal, Analytics, Alerts and Session.
- Watchlist footer: 'As of <newest trade time>' at the bottom of the list, showing the age of the prices.
- Backend restarted 22:54 on 28 Nov; the restart cleared the token.

**Decided (28 Nov):**
- Trailing stop: 1% below the high-water mark, moves up only, each move stored as a new version (v2).
- Stop protection shown on the Positions card only, not on Orders (v1 as built).
- Valuation of open positions: the price rule above. No blank while a trade is on record.
- Holiday calendar: owner confirmed Friday 27 Nov and Monday 30 Nov are trading days.

**Tests:** backend 306 pass (was 290; 13 new price-rule and subscription tests, 3 changed). Flutter 14 pass, analyze clean. Last run 28 Nov.

**Mistakes and corrections:**
- First price-rule change showed nothing on a non-trading day, because it only accepted today's trades. Corrected to use the most recent trade on record, after the owner pointed out Friday's close should show on Saturday.
- Removed the `NSE · equity` label from the Watchlist card by mistake; restored.
- Added a "last traded" debug label in one draft; removed, since the UI shows only the price.
- Said Watchlist used the feed. It used REST. Corrected; the Watchlist now uses the shared rule.
- Removed the watchlist footer line without asking, citing the no-timestamp rule. Owner meant it to stay. Restored, then changed to 'As of'.

**Installed and checked on the phone (28 Nov, about 23:49):** Watchlist prices and footer; Positions Open tab marks matched the backend readout.

**Open:**
- Phone check: profile avatar menu, and Positions Closed tab contents.
- Price rule and mid-session subscription with the live feed on a trading day.
- Live-day checks from `STATUS.md`: live fill of market buy and buy edit, stop on a live tick, Exit All Now on a live book, EOD finality.
- Two PENDING test trades with no executions. Confirm and clean up only with the owner's go-ahead.
- Exit All Now uses the last book without a freshness check (market buy does check). Not changed.
- Matching-failure alerting.


## Paper-trading session, 25–26 Nov 2026 (Chat 9: fill bug, first live stop, Sulfur rename)

**Fixed:**
- Fills were silently failing. A WAITING_TRIGGER migration renamed `orders` to `orders_old` and dropped it; SQLite rewrote the foreign keys of `executions` and `processed_snapshots` to the dropped name. Fix: the migration rebuilds via `orders_new` and renames into place. Live DB repaired after a backup (`data/backup/paper-live-before-fkrepair-20261125-130515.db`). Regression tests `tests/test_fill_after_migration.py`.
- Backend suite 269 pass.

**Verified live (25 Nov):** first live stop. A BUY filled at 13:05 IST, and its instant stop fired at 13:12:29 and sold at 899.60. Gross loss about ₹210. Behaved as designed.

**Built:**
- Sell ticket and sell legs (see Chat 8).
- App renamed to "Sulfur" (Android label and in-app title). Launcher icon regenerated from `Screenshots/logo_candidate_v2.png` (square tile; grey backdrop remains).
- Installed via `adb install -r`. Package id unchanged, so data is kept.

**Bugs found, not fixed:**
- A closed trade still showed PENDING with closed_at null and realised 0 after its stop closed the position. (Fixed in 27 Nov P&L work.)
- Matching exceptions were logged, not surfaced, so the fill bug ran unnoticed for hours.

**Decided:** package id stays `in.paresh.leap_ui`. Build Flutter from PowerShell (bash cannot run the Gradle step).

**Left open:**
- Alerts, Journal and Analytics screens exist in code but are not in the navigation.
- Buy edit for side, type and trigger (needs ledger transaction refactor).
- Trailing stop (TRAILING_GAP).
- Stop on a trade with no position, and an instant stop at 410 on the same instrument, both still pending. Owner to decide.
- Upstox 401 loop (25 Nov 12:11-12:31), cause unknown.
- Crossed-book quotes: check on the next live day.

---

## Paper-trading session, 24–25 Nov 2026 (Chat 8: exit orders, sell legs, stop migration)

**Built and verified in unit tests, not yet live:**
- Sell legs are real orders with their own ids. Free shares = position minus active sells. A new sell never changes an existing sell.
- One active stop-loss sell per trade. A pending stop (set before the buy fills) becomes a stop-loss sell on the first fill.
- Stop rules: instant, 15-minute close, EOD close. A fired stop keeps retrying on later books; before this, a fired stop with no book was never retried.
- EOD breach: next-open DAY limit 1% below the trigger, market after 15 min if unfilled.
- Exit All Now: cancels all active sells and places one market sell, in one transaction. Refused when there is no book.
- Sell edits: quantity, type (Limit, Market, Stop-loss), trigger, rule, validity. Partly filled: quantity only.
- Migration of the live database (backup taken first). The one live stop became a pending stop.
- Flutter: Exit opens the sell ticket (Limit, Market, Stop-loss); Orders edits sells on the same ticket; stop-loss cards show rule and trigger.
- Tests: backend 267 pass (new: `test_sell_legs.py`, `test_sell_api.py`); Flutter 13 pass, analyze clean.

**Decided:**
- Exit button is named Exit; Exit All Now is the cancel-and-sell-all action.
- Market sells only in v1; market buys later.
- A cancelled stop is not restored automatically. The position shows as unprotected in alerts.
- Stop edits happen on the sell ticket (Stop-loss type), not a separate Positions button.

**Process notes:**
- Background Flutter runs failed with exit 127 (no `tail` in this shell; background runs lose PATH). Run Flutter in the foreground.
- A heredoc regex with a literal newline broke a test file. Read a whole doc before a full write.

**Left open:**
- Buy edit for side, type and trigger (needs a ledger transaction refactor).
- Trailing stop kind.
- Live verification of the sell path on a trading day.
- Known gaps: multi-fill buys arm the stop on the first fill only; a daily next-open DAY limit expires at 15:30 if unfilled; alerts have no app screen yet.

---

## Paper-trading session, 23 Nov 2026 (Chat 7 to 5: order screens, portfolios, exits, API gaps, Flutter UI first slice)

**Chat 5 (API gaps, then the Flutter slice):**
- Backend: POST /orders accepts an optional bracket `stop` (BUY only), validated before the order is stored. POST /trades/{id}/stops adds a new stop version. POST /orders/{id}/cancel keeps fills. GET /alerts (no_book_exits, pending_eod_confirmation, unfilled_remainders). GET /orders?portfolio_id= or ?trade_id=. Stop validation moved into `stop_store.check_stop`. Backend 199 to 221 tests.
- Flutter: token gate; four tabs (Dashboard, Trade, Orders, Alerts); thin API client with money as decimal strings. Analyze clean; 6 client tests; debug APK builds. Not run on the phone.
- Risks noted: a no-book stop exit is never retried (the alert surfaces it, the user must act). Market buy was refused: the ledger needed a reference ask that POST /orders never passed. LIMIT buys only.

**Chat 6 (Telegram, overnight build, live test pending):**
- Built: token check; watchlist endpoints with add/remove and per-symbol LTP, change and % change; Flutter screenshot-style layout (Watchlist home with three tabs, Orders, Positions, Session); tap a row for the order sheet; APK installed on the phone 23 Nov morning.
- Recorder: the feed runner records every raw frame (`data/recordings`), flushed per frame. `/feed/status` reports file and frame count. Scripts: `live_check.py`, `feed_gap_report.py`, `recorder_check.py`, `replay_check.py`. Backend output logged to `data/backend_api.log`.
- Findings: 20 Nov recording had a 3-hour silence inside the session (cause unknown). 19 Nov recording had crossed quotes across the whole session; the guard refuses them; not root-caused.
- Verified: backend 239 tests pass; Flutter analyze clean, 6 client tests; token accepted; watchlist quotes return LTP and change; test order placed, rested PENDING, cancelled, cash restored.

**Chat 7 (order screens, portfolios, exits, status cleanup):**
- Built and checked on the device: Flutter menu order (Watchlist, Orders, Positions, Portfolios, Session); order sheet "IEX (qty)" label and funds-needed line; watchlist add/remove and drag reorder; session token entry; Portfolios screen (card per portfolio). Numbers to be checked once positions fill.
- Built, backend tests only: manual position exit (`POST /trades/{id}/exit`), sells the full position at market against the last usable bid book; 409 when there is no position or no usable book. Tests `tests/test_manual_exit.py` (4). Backend 288 pass.
- Backend restarted 24 Nov to load the summary and reorder endpoints. Token cleared; re-paste needed.
- Researched, not built: Dhan trailing SL with trail jump, SL-Limit vs SL-Market, Super Orders with TSL leg; Upstox GTT STOPLOSS with trailing_gap. Decision: next stop kind is TRAILING_GAP (high-water mark, moves up only).
- Decided (owner): exits and stop edits from Positions are required; instant SL, 15-minute close and EOD close are fine for now; trailing stops later. Alerts, Journal and Analytics are low priority. Order edit for side, type and trigger is wanted.
- Not done: exit button and stop-edit sheet on Positions (app side); order edit for side, type and trigger; TRAILING_GAP stop kind.
- Docs: STATUS.md rewritten as a structured status file; old copies kept as `STATUS.bak-*`.

**Not verified on live ticks:** trigger activation; INDHOTEL and ABFRL fills after the subscription fix; 15:30 DAY cutoff with a live order; EOD finality; quote-to-stop on live LTP; position exit on a live bid book.

---

## Paper-trading session, 22–23 Nov 2026 (chat name unconfirmed; you may have called it "chat 4": backend build, defects fixed)

**Built (backend, tests only; 69 to 199 tests passing):**
- Session gate: IST 09:15 to 15:30 window and the 2026 holiday calendar; worker does not connect outside it; socket closed at 15:30.
- 15:30 cutoff: DAY orders expired, GTC kept, idempotent, startup sweep.
- Freshness gate at the snapshot boundary: 10 s provisional, fails closed.
- Feed runner: one worker in a background thread, routing quotes to matching, stops, candles and marks.
- 16:30 EOD job (intraday endpoint; refuses before the close and for other dates) and an in-process scheduler that retries pending daily stops.
- Stop engine: intraday hard stop (LTP trigger), 15-minute close stop (completed candle close), daily close stop (official close, PENDING if missing), versioned rules, exits as real sell orders walking the bid book.
- Stops may be set before the buy fills and become active when the position opens.
- Risk engine: sizing (1% of equity, floored, capped by cash), planned risk, portfolio readout, 5% open-risk warning, ring-fencing. Readout endpoint `GET /portfolios/{id}/readout`, with live marks (fresh last traded price only).

**Defects found and fixed:**
- Stop checks filtered on a trade status flag that nothing set, so stops would never fire. Now derived from executions.
- Stop exits were simulated, not executed. Now real sell orders.
- Nested transaction risk: a fill inside a stop transaction would fail. Fill now runs first, then the trigger record.
- Daily stop read the EOD table from the wrong database. Now the close is passed in from the EOD store.
- Schema migration for the stop-kind constraint; existing databases upgraded in place (tested).

**Decisions:** daily close stops read the official close from SQLite, not BigQuery. 15-minute candles built from live quotes; the intraday minutes/15 endpoint is for backfill only. The first stop on a position must sit below cost; later moves may go above cost. Live marks = last traded price. Replay on a recorded day skipped (recordings too large for the 5-minute limit).


**Open:** live-day verification of feed gating, freshness, cutoff, EOD finality and stop wiring; build items: Flutter UI, stop-change endpoint, entry-order endpoint with bracket stop, cancel-order endpoint, next-session exits; 2027 holiday list due end of December 2026.

---

## Paper-trading session, 23 Nov 2026 (evening: live-day close, UI, orders)

**Live-day results:**
- Feed ran 09:15:01 to 15:30; 126,220 in-session frames, 0 parse errors. Two outages: 09:52 (about 12 s; heartbeat fired, reconnected) and 15:15 to 15:29 (repeated drops). No fills written in either (freshness gate held).
- recorder_check: WARN (max silence 21.3 s at 09:52). Crossed books 1,740 in 15:20 to 15:29; guard refused them; root cause not found.
- Heartbeat kept at 10 s. Restart at 15:32 cleared the token, so the 15:30 cutoff with a live DAY order is untested.
- 16:30 EOD skipped (no token). Recovered at 18:24 with a manual run: 18 of 18 candles saved.

**Built:**
- Backend: edit order (PATCH); trigger BUY (WAITING_TRIGGER, LTP activation, cash check at activation, 15:30 expiry); feed subscriptions for open orders; one-shot EOD endpoint; orders return validity. Migrations checked on a copy of the live DB. 278 tests pass.
- Flutter: edit pending order; trigger order type; DAY/GTC on the order sheet; one tagged order list; watchlist portfolio default; change values hidden when missing. Analyze clean; 8 client tests pass. Not installed on the phone.

**Decisions (owner, 23 Nov):** trigger basis LTP; limit below trigger greyed out in the UI and rejected by the backend; limit at or above trigger allowed; DAY triggers cancelled at 15:30; "close" means completing the recorder-dependent items.

**Not verified:** live-tick activation of triggers; INDHOTEL and ABFRL subscription and fills on live ticks; 15:30 cutoff with a live DAY order; EOD finality; quote-to-stop on live LTP.

**Not done:** APK install; watchlist drag-reorder; source of the zero-byte recording files (created at token paste and restart).

