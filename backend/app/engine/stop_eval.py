"""Stop triggers. The feed and EOD code call these entry points.

A trigger does not place an exit itself. It marks a stop-loss sell (WAITING_TRIGGER -> PENDING),
and the normal matcher fills it against the book. The feed runs the stop hook before the matcher
on each quote, so a fired stop can fill on the same tick. Rules and state: app/store/sell_legs.py.
"""

from __future__ import annotations

from decimal import Decimal

from app.store import sell_legs


def open_trade_ids(conn, instrument_key: str) -> list[str]:
    """Trades with an open position on this instrument (derived from executions)."""
    from app.store import ledger
    out = []
    for (tid,) in conn.execute("SELECT id FROM trades WHERE instrument_key = ?", (instrument_key,)):
        if ledger.position(conn, tid)[0] > 0:
            out.append(tid)
    return out


def evaluate_intraday(conn, instrument_key: str, ltp: Decimal, snapshot, ts_ms: int) -> list[str]:
    return sell_legs.activate_intraday(conn, instrument_key, Decimal(str(ltp)), ts_ms)


def evaluate_candle15(conn, instrument_key: str, candle, snapshot, ts_ms: int) -> list[str]:
    return sell_legs.activate_candle(conn, instrument_key, candle, ts_ms)


def evaluate_daily(conn, instrument_key: str, trade_date: str, ts_ms: int,
                   official_close: str | None) -> dict[str, str]:
    return sell_legs.evaluate_daily(conn, instrument_key, trade_date, official_close, ts_ms)
