"""Candles for the chart, straight from Upstox REST.

Two endpoints make one series: the historical candle endpoint for completed sessions, and the
intraday endpoint for the session still running (the only place today's bars exist). Every bar is
Upstox's own OHLCV, so volume is the broker's traded volume, not something derived from ticks.

Nothing here stores or logs the token. Errors carry the HTTP status and a reason only.

Range limits that shape the calls (Upstox v3, verified against the live API):
  minutes 1-15   history from 2022, at most one month per request
  minutes 16-300 history from 2022, at most one quarter per request
  days           history from 2000, at most one decade per request
  weeks, months  no range limit
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal, InvalidOperation

import requests

from app.feed.upstox_rest import TIMEOUT, UpstoxError

HISTORY_URL = "https://api.upstox.com/v3/historical-candle"
INTRADAY_URL = "https://api.upstox.com/v3/historical-candle/intraday"
SESSION_MINUTES = 375            # 09:15 to 15:30, the bars a session can hold at 1 minute
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# label the app asks for -> (unit, interval, minutes per bar, max calendar days per request, 0 = no cap)
INTERVALS: dict[str, tuple[str, int, int, int]] = {
    "5m": ("minutes", 5, 5, 31),
    "15m": ("minutes", 15, 15, 31),
    "75m": ("minutes", 75, 75, 92),
    "day": ("days", 1, 0, 3650),
    "week": ("weeks", 1, 0, 0),
}
# Intervals whose bar in progress can be read from the intraday endpoint. Upstox serves the
# current day's forming bar for day as well as minutes; weeks and months it refuses (HTTP 400).
LIVE_INTERVALS = frozenset({"5m", "15m", "75m", "day"})


def _get(url: str, token: str) -> dict:
    try:
        r = requests.get(url, timeout=TIMEOUT,
                         headers={"Accept": "application/json",
                                  "Authorization": f"Bearer {token}"})
    except requests.RequestException as e:
        raise UpstoxError(None, f"network error: {type(e).__name__}") from e
    if r.status_code == 401:
        raise UpstoxError(401, "token rejected by Upstox (expired or invalid)")
    if r.status_code == 400:
        # A bad range or interval is a caller mistake, and Upstox names it; pass the reason on.
        raise UpstoxError(400, "Upstox rejected the candle request (range or interval)")
    if r.status_code >= 400:
        raise UpstoxError(r.status_code, f"Upstox returned HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise UpstoxError(r.status_code, "Upstox returned a non-JSON body") from e


def _candles(body: dict) -> list[list]:
    data = body.get("data") or {}
    rows = data.get("candles") or []
    return [c for c in rows if isinstance(c, list) and len(c) >= 6]


def _ts_ms(stamp: str) -> int:
    """Upstox stamps are ISO with the IST offset; the app works in epoch milliseconds."""
    return int(round(dt.datetime.fromisoformat(stamp).timestamp() * 1000))


def _dec(value) -> str | None:
    try:
        return str(Decimal(str(value)))
    except (InvalidOperation, TypeError):
        return None


def _bar(row: list) -> dict | None:
    o, h, lo, c = (_dec(row[1]), _dec(row[2]), _dec(row[3]), _dec(row[4]))
    if None in (o, h, lo, c):
        return None
    vol = row[5]
    return {"t": _ts_ms(row[0]), "o": o, "h": h, "l": lo, "c": c,
            "v": int(vol) if isinstance(vol, (int, float)) else 0}


def _days_back(interval: str, bars: int) -> int:
    """Calendar days to ask for, so `bars` bars come back even across weekends and holidays."""
    _, _, minutes, cap = INTERVALS[interval]
    if minutes == 0:                     # daily and weekly: bars are sessions, ~5.5 a week
        per_bar_days = 1.5 if interval == "day" else 8.0
    else:                                # intraday: bars within a 375-minute session
        per_bar_days = 1.6 * (minutes / SESSION_MINUTES)
    days = math.ceil(bars * per_bar_days) + 7
    return min(days, cap) if cap else days


def _history(token: str, key: str, interval: str, start: dt.date, end: dt.date) -> list[dict]:
    unit, n, _, _ = INTERVALS[interval]
    url = f"{HISTORY_URL}/{key}/{unit}/{n}/{end.isoformat()}/{start.isoformat()}"
    return [b for b in map(_bar, _candles(_get(url, token))) if b is not None]


def _intraday(token: str, key: str, interval: str) -> list[dict]:
    unit, n, _, _ = INTERVALS[interval]
    url = f"{INTRADAY_URL}/{key}/{unit}/{n}"
    return [b for b in map(_bar, _candles(_get(url, token))) if b is not None]


def today_ist() -> dt.date:
    return dt.datetime.now(IST).date()


def bars_for(token: str, key: str, interval: str, bars: int,
             before: dt.date | None = None) -> list[dict]:
    """The newest `bars` candles, ending on `before` (default: today), oldest first.

    For any interval with a bar in progress the running period's bar comes from the intraday
    endpoint. Duplicate timestamps keep the intraday row, which is the fresher copy of today's
    last bar.
    """
    if interval not in INTERVALS:
        raise ValueError(f"unknown interval: {interval}")
    if bars < 1:
        raise ValueError("bars must be at least 1")
    end = before or today_ist()
    start = end - dt.timedelta(days=_days_back(interval, bars))
    rows = _history(token, key, interval, start, end)
    if interval in LIVE_INTERVALS and end >= today_ist():
        # The bar still forming: the historical endpoint only has finished periods, so today's
        # candle has to come from the intraday one or the chart's newest bar would be yesterday.
        rows = rows + _intraday(token, key, interval)
    # One row per timestamp. The later source in the list wins, so intraday overrides history.
    merged = {b["t"]: b for b in rows}
    ordered = [merged[t] for t in sorted(merged)]
    return ordered[-bars:]


def apply_live(bars: list[dict], mark: Decimal | str | None) -> list[dict]:
    """Fold the live price into the last bar while it is still forming.

    Only touches a bar from today: a finished session's candles are left exactly as Upstox sent
    them, so history never changes under the chart.
    """
    if not bars or mark is None:
        return bars
    try:
        price = Decimal(str(mark))
    except InvalidOperation:
        return bars
    last = bars[-1]
    if dt.datetime.fromtimestamp(last["t"] / 1000, IST).date() != today_ist():
        return bars
    high = max(Decimal(last["h"]), price)
    low = min(Decimal(last["l"]), price)
    patched = dict(last, h=str(high), l=str(low), c=str(price))
    return bars[:-1] + [patched]
