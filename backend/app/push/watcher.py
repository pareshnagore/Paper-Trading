"""State watcher: turns conditions that need the owner's attention into push events.

The Alerts screen derives the same conditions on demand. This module runs the queries on a timer and
emits an event the first time each condition appears, so the phone buzzes once, not every tick.
Dedupe keys carry an order id (which is unique for ever) or the trade id plus the IST date, so a
condition that comes back on a later day can alert again, but never twice in one day.

Trading conditions are emitted during the session only; the expiry sweep is emitted after the close,
where it belongs (the 15:30 cutoff is the moment an exit order stops protecting anyone).
"""

from __future__ import annotations

import logging
import threading

from app.push import outbox

log = logging.getLogger("push.watcher")

ROUTE = {"route": "alerts"}


def _symbol(conn, trade_id: str) -> str:
    row = conn.execute(
        "SELECT COALESCE(i.symbol, t.instrument_key) FROM trades t "
        "LEFT JOIN instruments i ON i.instrument_key = t.instrument_key WHERE t.id = ?",
        (trade_id,)).fetchone()
    return row[0] if row else trade_id


def _one(conn, kind, key, title, body) -> int:
    return 1 if outbox.emit(conn, kind, key, title, body, ROUTE) else 0


def scan(conn, now=None, match_failures: list[dict] | None = None) -> int:
    """Emit events for every attention item not pushed before. Returns how many were new."""
    from app.store import ledger, sell_legs

    now = now or outbox.now_ist()
    day = now.date().isoformat()
    emitted = 0

    # A held position with nothing protecting it. Worth a buzz only while the market is open, since
    # the exit expiry sweep covers the after-close case.
    if outbox.in_session(now):
        trade_ids = [r[0] for r in conn.execute("SELECT id FROM trades").fetchall()]
        books = ledger.books_for(conn, trade_ids)
        protected = sell_legs.protected_trades(conn)
        for tid in trade_ids:
            qty = books[tid][0]
            if qty <= 0 or tid in protected:
                continue
            emitted += _one(conn, "PROTECT", f"PROTECT:{tid}:{day}",
                            f"{_symbol(conn, tid)}: no stop on your position",
                            f"Holding {qty} shares with nothing protecting them.")

        # A stop that fired but has not filled: the position is still exposed.
        for r in conn.execute(
                "SELECT o.id, o.trade_id, o.qty, o.filled_qty, o.sl_kind, o.trigger_price FROM orders o"
                " WHERE o.sl_kind IS NOT NULL AND o.status = 'PENDING' AND o.triggered_at_ms IS NOT NULL"
                " AND o.filled_qty < o.qty"):
            emitted += _one(conn, "STOP", f"STOP:{r['id']}",
                            f"{_symbol(conn, r['trade_id'])}: stop fired, exit not filled",
                            f"{r['sl_kind']} at {r['trigger_price']}: {r['filled_qty']} of {r['qty']} filled."
                            " It keeps retrying on the next book.")

        # A daily-close stop waiting for the official close.
        for r in conn.execute(
                "SELECT id, trade_id, eod_pending_date FROM orders WHERE eod_pending_date IS NOT NULL"
                " AND status = 'WAITING_TRIGGER'"):
            emitted += _one(conn, "STOP", f"PENDING_EOD:{r['id']}",
                            f"{_symbol(conn, r['trade_id'])}: daily stop awaiting the close",
                            f"Breached; the exit waits for the official close of {r['eod_pending_date']}.")

        # An exit that closed partly filled.
        for r in conn.execute(
                "SELECT id, trade_id, side, qty, filled_qty FROM orders WHERE status = 'CANCELLED'"
                " AND reason = 'UNFILLED_REMAINDER_CANCELLED'"):
            emitted += _one(conn, "ORDER", f"UNFILLED:{r['id']}",
                            f"{_symbol(conn, r['trade_id'])}: exit only partly filled",
                            f"{r['side']} {r['filled_qty']} of {r['qty']} filled; the rest was cancelled. "
                            "Check how many shares are still held.")

        # An order the matcher could not process at all.
        for f in (match_failures or []):
            emitted += _one(conn, "ORDER", f"MATCH_FAIL:{f.get('order_id')}",
                            "An order is not being processed",
                            f"order {f.get('order_id')}: {f.get('error', 'error')} "
                            f"(seen {f.get('count', 1)}x)")

        # An order the venue refused.
        for r in conn.execute(
                "SELECT id, trade_id, side, qty, reason FROM orders WHERE status = 'REJECTED'"):
            emitted += _one(conn, "ORDER", f"REJECTED:{r['id']}",
                            f"{_symbol(conn, r['trade_id'])}: {r['side'].lower()} rejected",
                            f"{r['qty']} shares: {r['reason'] or 'no reason recorded'}")

    # A DAY exit that expired at the cutoff, leaving the position unprotected. After the close only.
    if outbox.after_close(now):
        import datetime as _dt
        from app.feed import market_hours as mh

        cutoff_ms = int(mh.last_cutoff_before(now).timestamp() * 1000)
        for r in conn.execute(
                "SELECT id, trade_id, qty, filled_qty FROM orders WHERE side = 'SELL' AND validity = 'DAY'"
                " AND status = 'EXPIRED' AND reason = 'DAY_ORDER_CUTOFF' AND filled_qty < qty"
                " AND updated_at_ms >= ?", (cutoff_ms,)):
            qty, _ = ledger.position(conn, r["trade_id"])
            if qty <= 0 or sell_legs.current_stop(conn, r["trade_id"]) is not None:
                continue
            emitted += _one(conn, "EXPIRED", f"EXPIRED:{r['id']}",
                            f"{_symbol(conn, r['trade_id'])}: exit expired, position unprotected",
                            f"{r['qty'] - r['filled_qty']} shares unfilled at 15:30; still holding {qty}."
                            " Place an exit for tomorrow.")
    return emitted


class Watcher(threading.Thread):
    """Scans on a timer while the process runs."""

    def __init__(self, conn_factory, interval: float = 20.0, failures_getter=None) -> None:
        super().__init__(daemon=True, name="push-watcher")
        self._conn_factory = conn_factory
        self._interval = interval
        self._failures_getter = failures_getter or (lambda: [])
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            conn = self._conn_factory()
            try:
                scan(conn, match_failures=self._failures_getter())
            except Exception:  # noqa: BLE001 - a watcher failure must not stop trading
                log.exception("push watcher scan failed")
            finally:
                conn.close()

    def stop(self) -> None:
        self._stop.set()
