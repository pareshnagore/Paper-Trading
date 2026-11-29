"""Upstox REST calls used by the app: token check and latest prices.

The token is passed in per call from api.py (held in memory there). Nothing here stores it,
logs it, or returns it. Errors carry only the HTTP status and the reason, never the token.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

import requests

PROFILE_URL = "https://api.upstox.com/v2/user/profile"
# Full quotes: last_price plus ohlc.close (previous close) in one call. The LTP-only and OHLC
# endpoints are marked deprecated in the Upstox docs, so they are not used.
FULL_QUOTE_URL = "https://api.upstox.com/v2/market-quote/quotes"
TIMEOUT = 10
MAX_KEYS = 500


class UpstoxError(Exception):
    def __init__(self, status: int | None, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _get(url: str, token: str, params: dict | None = None) -> dict:
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT,
                         headers={"Accept": "application/json",
                                  "Authorization": f"Bearer {token}"})
    except requests.RequestException as e:
        raise UpstoxError(None, f"network error: {type(e).__name__}") from e
    if r.status_code == 401:
        raise UpstoxError(401, "token rejected by Upstox (expired or invalid)")
    if r.status_code >= 400:
        raise UpstoxError(r.status_code, f"Upstox returned HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise UpstoxError(r.status_code, "Upstox returned a non-JSON body") from e


def check_token(token: str) -> dict:
    """Cheapest authenticated call: the user profile. Returns a small, non-sensitive summary."""
    body = _get(PROFILE_URL, token)
    data = body.get("data") or {}
    # Only a status and a user type; no name, email or account id leaves the backend.
    return {"ok": True, "user_type": data.get("user_type")}


def _dec(v) -> str | None:
    if v is None:
        return None
    try:
        return str(Decimal(str(v)))
    except InvalidOperation:
        return None


def quotes(token: str, keys: list[str]) -> dict[str, dict]:
    """Per instrument key: {ltp, prev_close, change, change_pct, last_trade_ms}. Decimal strings or None.

    Change comes from Upstox's net_change, which the docs define as the change from yesterday's
    close to the last traded price. ohlc.close is NOT used for change: the docs define it as the
    most recent close of the current candle, which equals the LTP during the session (a bug found
    on 23 Nov: change always showed 0). prev_close is derived as ltp - net_change.
    change_pct = change / prev_close * 100. Missing inputs give None; nothing is substituted.
    Upstox keys the response by 'EXCHANGE:SYMBOL'; the instrument_token field maps it back.
    """
    if not keys:
        return {}
    if len(keys) > MAX_KEYS:
        raise UpstoxError(None, f"more than {MAX_KEYS} keys in one request")
    body = _get(FULL_QUOTE_URL, token, params={"instrument_key": ",".join(keys)})
    out: dict[str, dict] = {}
    for resp_key, item in (body.get("data") or {}).items():
        ik = item.get("instrument_token") or resp_key
        ltp = _dec(item.get("last_price"))
        change = _dec(item.get("net_change"))
        prev = None
        pct = None
        if ltp is not None and change is not None:
            prev_d = Decimal(ltp) - Decimal(change)
            prev = str(prev_d)
            if prev_d != 0:
                pct = str((Decimal(change) / prev_d * 100).quantize(Decimal("0.01")))
        ltt = item.get("last_trade_time")  # ms epoch of the last trade; the freshness check uses it
        ltt_ms = int(ltt) if str(ltt or "").isdigit() else None
        out[ik] = {"ltp": ltp, "prev_close": prev, "change": change, "change_pct": pct,
                   "last_trade_ms": ltt_ms}
    return out
