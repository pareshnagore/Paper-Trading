"""Feed worker: one websocket, auto-reconnect with bounded backoff, resubscribe.

Callers supply an on_event(QuoteEvent | StatusEvent) callback. The worker
never calls the matching engine directly; the caller decides what to do with
each event (this keeps the engine pure and testable).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Awaitable, Callable

import requests
import websockets

from datetime import datetime
from app.feed.adapter import QuoteEvent, StatusEvent, parse_frame
from app.feed import market_hours as mh

log = logging.getLogger("feed")
# Longest single sleep while waiting for the session to open; keeps stop() responsive.
SESSION_WAIT_CHUNK_S = 60.0

AUTH_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"
BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 30.0
# Feed-level silence limit: no frame of any kind for this long means the socket
# is dead. Provisional; set from recordings (docs/feed_findings.md).
HEARTBEAT_S = 10.0

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def authorize(token: str) -> str:
    r = requests.get(AUTH_URL, headers={"Accept": "application/json",
                                        "Authorization": f"Bearer {token}"}, timeout=20)
    r.raise_for_status()
    return r.json()["data"]["authorized_redirect_uri"]


async def _recv_or_stop(ws, timeout: float, stop: asyncio.Event) -> bytes:
    """ws.recv() with a timeout that also wakes immediately when stop is set.

    Raises asyncio.TimeoutError on timeout OR on stop (the caller checks stop).
    """
    recv_task = asyncio.ensure_future(ws.recv())
    stop_task = asyncio.ensure_future(stop.wait())
    try:
        done, _ = await asyncio.wait({recv_task, stop_task}, timeout=timeout,
                                     return_when=asyncio.FIRST_COMPLETED)
        if recv_task in done:
            return recv_task.result()
        raise asyncio.TimeoutError
    finally:
        for t in (recv_task, stop_task):
            if not t.done():
                t.cancel()


class FeedWorker:
    def __init__(self, token: str, on_event: Callable[[object], Awaitable[None]],
                 recorder=None, health=None, on_reconnect=None):
        self._token = token
        self._on_event = on_event
        self._recorder = recorder
        self._health = health  # optional: object whose last_frame_ms is updated per frame
        self._on_reconnect = on_reconnect  # optional: called after each reconnect (frames may be lost)
        self._keys: set[str] = set()
        self._ws = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        self.last_receive_ms: int | None = None
        # Shared with the API boundary: last frame of ANY kind, wall-clock ms. None = none yet.
        self.last_frame_ms: int | None = None
        self.connected = False
        self.heartbeat_s: float = HEARTBEAT_S
        self.reconnects = 0
        self.heartbeat_timeouts = 0

    async def subscribe(self, keys: list[str]) -> None:
        """Add instrument keys. Sent immediately if connected; resent on reconnect."""
        new = [k for k in keys if k not in self._keys]
        self._keys.update(new)
        if new and self._ws is not None:
            await self._send("sub", new)

    async def unsubscribe(self, keys: list[str]) -> None:
        gone = [k for k in keys if k in self._keys]
        self._keys.difference_update(gone)
        if gone and self._ws is not None:
            await self._send("unsub", gone)

    async def _send(self, method: str, keys: list[str]) -> None:
        async with self._lock:
            msg = {"guid": f"{method}-{int(time.time()*1000)}", "method": method,
                   "data": {"instrumentKeys": keys, "mode": "full"}}
            await self._ws.send(json.dumps(msg).encode("utf-8"))

    async def _wait_for_session(self) -> bool:
        """Sleep until the NSE session is open. Returns False if stop() was called."""
        while not self._stop.is_set():
            now = datetime.now(mh.IST)
            if mh.in_session(now):
                return True
            nxt = mh.next_open(now)
            wait_s = min((nxt - now).total_seconds(), SESSION_WAIT_CHUNK_S)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=max(wait_s, 0.1))
            except asyncio.TimeoutError:
                pass
        return False

    async def run(self) -> None:
        backoff = BACKOFF_START_S
        attempt = 0
        while not self._stop.is_set():
            # Connection gate: no authorize, no socket, no heartbeat outside the session.
            if not await self._wait_for_session():
                break
            attempt += 1
            frame_seen = False  # reset per attempt; set True on the first frame of a live socket
            try:
                uri = await asyncio.to_thread(authorize, self._token)
                async with websockets.connect(uri, ping_interval=20, max_size=None) as ws:
                    self._ws = ws
                    self.connected = True
                    # The backoff resets only once a connection has delivered a frame. A socket that
                    # opens and then stays silent (seen 23 Nov after 15:15) must not reset it.
                    frame_seen = False
                    log.info("connect attempt=%d keys=%d", attempt, len(self._keys))
                    if self._keys:
                        await self._send("sub", sorted(self._keys))
                    conn_t0 = time.monotonic()
                    conn_frames = 0
                    conn_last_exch_ms = None  # exchange timestamp of last quote on this connection
                    conn_end = "stop"
                    try:
                        while not self._stop.is_set():
                            now = datetime.now(mh.IST)
                            if not mh.in_session(now):
                                # 15:30 (or holiday): close the socket, do not reconnect.
                                conn_end = "session_closed"
                                log.info("session closed; disconnecting")
                                break
                            to_close = (mh.session_close(now) - now).total_seconds()
                            timeout = max(min(self.heartbeat_s, to_close), 0.1)
                            try:
                                raw = await _recv_or_stop(ws, timeout, self._stop)
                            except asyncio.TimeoutError:
                                if self._stop.is_set():
                                    conn_end = "stop"
                                    break
                                if mh.in_session(datetime.now(mh.IST)) and timeout >= self.heartbeat_s:
                                    # No frame of any kind within the window: the socket is dead
                                    # even if TCP has not noticed. Force a reconnect.
                                    self.heartbeat_timeouts += 1
                                    conn_end = "heartbeat_timeout"
                                    log.warning("heartbeat timeout after %.1fs; reconnecting", self.heartbeat_s)
                                    break
                                continue  # close boundary reached; loop re-checks the session
                            recv_ms = time.time_ns() // 1_000_000
                            self.last_receive_ms = recv_ms
                            self.last_frame_ms = recv_ms
                            if not frame_seen:
                                frame_seen = True
                                backoff = BACKOFF_START_S  # a live connection: now the backoff may reset
                            if self._health is not None:
                                self._health.last_frame_ms = recv_ms
                            conn_frames += 1
                            if self._recorder is not None:
                                self._recorder.write(raw, recv_ms)
                            for ev in parse_frame(raw, recv_ms):
                                if isinstance(ev, QuoteEvent):
                                    conn_last_exch_ms = ev.exchange_ts_ms
                                await self._on_event(ev)
                    finally:
                        # One line per connection: lets a session separate real silence
                        # from reconnect cycles, and shows how stale the last quote was.
                        log.info("conn_end reason=%s frames=%d life_s=%.1f last_exch_ms=%s",
                                 conn_end, conn_frames, time.monotonic() - conn_t0,
                                 conn_last_exch_ms)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - any failure -> reconnect
                log.warning("feed error: %s; retry in %.1fs", exc, backoff)
            finally:
                self._ws = None
                self.connected = False
            if self._stop.is_set():
                break
            self.reconnects += 1
            log.info("disconnected; reconnect #%d in %.1fs", self.reconnects, backoff)
            if self._on_reconnect is not None:
                try:
                    self._on_reconnect()
                except Exception:  # noqa: BLE001 - the reconnect itself must proceed
                    log.exception("on_reconnect hook failed; reconnecting anyway")
            await asyncio.sleep(backoff)
            # Grow the wait only after a connection that delivered nothing. A live connection
            # (frames seen) leaves the minimum in place, so the next reconnect starts from it.
            if not frame_seen:
                backoff = min(backoff * 2, BACKOFF_MAX_S)

    def stop(self) -> None:
        self._stop.set()
