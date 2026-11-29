# Live test checklist: paper-trading app

Use this on each trading day. Check the boxes in order.

## Before 09:15 IST (about 08:50)

1. **Phone on Tailscale.** Open the Tailscale app on the phone and confirm the VPN is on.
2. **Start the backend.** Double-click `D:\Hermes\leap\backend\run_api.bat`. Keep the window open.
   - Note: this window is the only copy of the backend. Closing it stops the feed.
3. **Run the live check on the PC:**
   ```
   cd D:\Hermes\leap
   .venv\Scripts\python.exe scripts\live_check.py
   ```
   Expect `token present` to FAIL until step 4. Everything else should show PASS or SKIP.
4. **Paste today's Upstox token.** On the phone: Session tab, paste the token, tap **Save token and restart feed**. The check card should say "Accepted by Upstox". Paste it before 09:15, since a restart clears it.
5. **Re-run the live check.** It should now show token accepted. Feed status shows "Feed not running" until 09:15 (it's expected outside the session).

## 09:15 to 09:30 (open)

6. **Watch the feed start.** The Session tab should change to "Feed live" within a minute of 09:15.
7. **Watch prices.** On the Watchlist tab, LTP and change should update about every 5 s.
8. **Run the live check at about 09:30.** Feed should be PASS, not SKIP.

## During the session

9. **Test an order.** Tap a symbol, use the order sheet. Use a LIMIT buy well below the LTP so it rests, then cancel it from Orders. This tests the order path without a fill.
10. **Note anything odd** in a list: prices stuck, rows missing, errors shown. I'll read the backend window output afterwards.

## After 15:30 (close)

11. **Run the feed gap report** on the day's recording, if one was written:
    ```
    .venv\Scripts\python.exe scripts\feed_gap_report.py data\recordings\<file>.jsonl
    ```
    Compare the in-session p99.9 to the 10 s heartbeat.
12. **Run the live check.** Expect the feed to be "closed" or stale, since the cutoff stops matching.
13. **Save the backend window output.** Copy the text from the backend window into a file, or tell me and I will read it from the session.

## What to send me afterwards

- The live check output (steps 3, 5, 8, 12).
- Anything you saw on the phone that looked wrong.
- The backend window output, or the last 100 lines of it.

## Recording

- The backend records every raw frame to `data\recordings\<UTC stamp>.jsonl` from the moment a token is pasted. A new file starts on each paste.
- After the session, check it:
  ```
  .venv\Scripts\python.exe scripts\recorder_check.py data\recordings\<file>.jsonl
  ```
  Read the `long in-session silence` and `session-window book quality` lines. Those are the two open findings.
- Backend output is in `data\backend_api.log`.

## Known open items to watch for

- **Crossed books.** The recordings show crossed bid/ask books. The matching guard refuses them. If you see an order fill at a price that looks wrong, tell me.
- **Change figure.** Change and % come from Upstox's previous close. If a row shows no change, that field was missing from Upstox's response for that symbol.
- **Token is memory only.** If the backend restarts, paste the token again.
