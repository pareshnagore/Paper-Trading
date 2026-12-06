"""Push events: an outbox written with the state change, drained by a background sender.

Why an outbox: a fill happens inside a database transaction on the feed thread. Sending there would
put a network call inside that transaction, so instead the event row is inserted in the same
transaction (it commits with the fill, or not at all) and a sender thread delivers it afterwards.

One push per event, ever: `dedupe_key` is UNIQUE and inserts use INSERT OR IGNORE. State-derived
events (a position with no stop) are keyed with the IST date, so the same condition can alert once
on a later day but never twice in one day.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import threading
import time

from app.feed import market_hours as mh
from app.push import fcm

log = logging.getLogger("push.outbox")

MAX_ATTEMPTS = 3

# Trading events may only go out during the session; the expiry and day-summary events belong after
# the close (owner's decision, 6 Dec 2026).
SESSION_KINDS = ("FILL", "STOP", "PROTECT", "ORDER")


def emit(conn, kind: str, dedupe_key: str, title: str, body: str, data: dict | None = None) -> bool:
    """Record one push event. Returns True when it was new (False when it had already been sent)."""
    cur = conn.execute(
        "INSERT OR IGNORE INTO push_events(kind, dedupe_key, title, body, data_json, created_at_ms)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (kind, dedupe_key, title, body, json.dumps(data or {}), int(time.time() * 1000)))
    return cur.rowcount > 0


def pending(conn, limit: int = 20):
    return conn.execute(
        "SELECT id, kind, dedupe_key, title, body, data_json, attempts FROM push_events"
        " WHERE sent_at_ms IS NULL AND attempts < ? ORDER BY id LIMIT ?",
        (MAX_ATTEMPTS, limit)).fetchall()


def mark_sent(conn, event_id: int, when_ms: int | None = None) -> None:
    conn.execute("UPDATE push_events SET sent_at_ms = ?, attempts = attempts + 1 WHERE id = ?",
                 (when_ms or int(time.time() * 1000), event_id))


def mark_failed(conn, event_id: int, error: str) -> None:
    conn.execute("UPDATE push_events SET attempts = attempts + 1, last_error = ? WHERE id = ?",
                 (error, event_id))


def live_tokens(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT token FROM push_tokens WHERE dead = 0")]


def register_token(conn, token: str, platform: str = "android") -> None:
    now = int(time.time() * 1000)
    conn.execute(
        "INSERT INTO push_tokens(token, platform, created_at_ms, last_seen_ms, dead)"
        " VALUES (?, ?, ?, ?, 0) ON CONFLICT(token) DO UPDATE SET"
        " last_seen_ms = excluded.last_seen_ms, dead = 0", (token, platform, now, now))


def mark_token_dead(conn, token: str) -> None:
    conn.execute("UPDATE push_tokens SET dead = 1 WHERE token = ?", (token,))


def now_ist():
    return _dt.datetime.now(mh.IST)


def in_session(now=None) -> bool:
    return mh.in_session(now or now_ist())


def after_close(now=None) -> bool:
    now = now or now_ist()
    return not mh.in_session(now) and mh.is_trading_day(now.date())


def window_allows(kind: str, now=None) -> bool:
    """Trading events only inside the session; expiry and day-summary events only after the close."""
    if kind in SESSION_KINDS:
        return in_session(now)
    return True


def drain_once(conn, sender=None, now=None) -> int:
    """Send every deliverable pending event. Returns how many reached FCM."""
    sender = sender or fcm.send
    tokens = live_tokens(conn)
    if not tokens:
        return 0
    sent = 0
    for row in pending(conn):
        if not window_allows(row["kind"], now):
            continue
        data = json.loads(row["data_json"] or "{}")
        delivered_any = False
        for token in tokens:
            ok, err = sender(token, row["title"], row["body"], data)
            if ok:
                delivered_any = True
            elif err == "UNREGISTERED":
                mark_token_dead(conn, token)
            elif err == "DISABLED":
                return sent
            else:
                mark_failed(conn, row["id"], err or "unknown")
                break
        if delivered_any:
            mark_sent(conn, row["id"])
            sent += 1
    return sent


class Sender(threading.Thread):
    """Drains the outbox every few seconds while the process runs."""

    def __init__(self, conn_factory, interval: float = 5.0) -> None:
        super().__init__(daemon=True, name="push-sender")
        self._conn_factory = conn_factory
        self._interval = interval
        self._stop = threading.Event()

    def run(self) -> None:
        while not self._stop.wait(self._interval):
            conn = self._conn_factory()
            try:
                drain_once(conn)
            except Exception:  # noqa: BLE001 - the sender must outlive a bad event
                log.exception("push drain failed")
            finally:
                conn.close()

    def stop(self) -> None:
        self._stop.set()
