# Leap: to-do

Open items for the next session. Numbers follow the 14-item list of 4 Dec 2026. Items 1 (test-trade cleanup) and 11 (algo HTTP retry) are done and not listed.

Current state: `STATUS.md`. History: `progress.md`.

## Leap backend

2. **Matching-failure alerting (alert batch).** Matcher exceptions are only logged, so nobody sees them. The 25 Nov fill bug ran for hours this way. Fix: record each failure and show it in `GET /alerts`.
3. **Exit All Now freshness.** Exit All Now sells against the last order book without checking that it is fresh. Market buy already checks. Fix: apply the same check and refuse the exit on a stale book.
4. **Multi-fill buy stops.** A buy that fills in parts arms its stop-loss for the first fill only, so later fills are unprotected. Fix: size the stop to the full filled quantity.
5. **DAY next-open limit expiry (alert batch).** A next-open DAY exit left unfilled at 15:30 expires, and the position stays unprotected with no warning. Owner asked for an alert now, through `GET /alerts`.

## Phase 2 (decided, not built)

6. **Trailing stop, 1% (TRAILING_GAP).** Decided 28 Nov. The stop follows the high-water mark 1% below it, moves up only, and each move is stored as a new version.
7. **Alerts, Journal and Analytics screens.** They exist in code but are not in the app navigation.
8. **Ledger screen.** Planned with the profile menu.
9. **Volume Scans portfolio.** BTST and DAY orders, 5-slot cap. Deferred.
10. **Charges model.** All P&L is gross today. Brokerage and taxes are not modelled.

## Decided, to do

12. **Migrate old stop rows to SL orders.** `stop_rules` is the pre-25 Nov stop model. One row is still read by the old code path. Check its state first, then create the SL order and retire the old row.
13. **Push notifications.** Owner wants push alerts. Provider chosen: FCM (same approach as Sirious, recommended)

## Owner decisions needed

14. **Pre-entry stop view in the order-edit sheet.** Show the waiting stop (`pending_stops`) inside the order-edit sheet, so it can be seen and changed before the buy fills. Design not confirmed.

## Alert batch (build later, in one go)

Items 2 and 5 are alerts. The batch also covers:
- Matcher exception (item 2).
- Exit All Now refused on a stale or missing book (item 3). Today only "no book" surfaces.
- Position with partial stop coverage (item 4).
- Trigger hook failure. The 1 Dec bug produced 3,032 of these with no alert.
- Feed outage longer than a set threshold in market hours.
- Daily EOD skipped (no token at 16:30).
- Algo job failure or a missing run (algo side, if wanted on the phone too).

Existing alerts: `no_book_exits`, `pending_eod_confirmation`, `unfilled_remainders`.
