"""Feed runner: owns one FeedWorker in a background thread inside the API process.

Started by POST /session/token (the token is held in memory only and passed here
directly; it is never written to disk or logged). Quotes are routed to the same
matching path as POST /snapshots, with two extra gates:

- Matching only while the feed reports NORMAL_OPEN (session.SessionState).
- Quotes whose exchange timestamp belongs to an earlier IST day are dropped
  (freshness.is_current_session_quote).

The worker writes each frame's receive time into the shared health holder, which
is what the freshness gate in the API reads.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Callable

from app.feed.adapter import IndexEvent, QuoteEvent, StatusEvent
from app.feed.freshness import is_current_session_quote
from app.feed.session import SessionState
from app.feed.worker import FeedWorker

log = logging.getLogger("runner")

Matcher = Callable[[str, object], dict]  # (instrument_key, DepthSnapshot) -> summary


class FeedRunner:
    def __init__(self, token: str, keys: list[str], matcher: Matcher, health,
                 on_quote_hook=None, on_gap_hook=None, marks=None, recorder=None,
                 trigger_hook=None) -> None:
        self._token = token
        self._marks = marks  # optional MarkBook: last traded price per instrument
        self._recorder = recorder  # optional FrameRecorder: every raw frame, with receive time
        self._keys: set[str] = set(keys)
        self._matcher = matcher
        self._health = health            # object with a writable last_frame_ms attribute
        # Stop wiring hooks (optional). on_quote_hook(instrument_key, ts_ms, ltp, snapshot)
        # runs for every current-session quote; on_gap_hook(instrument_key) on reconnect.
        self._on_quote_hook = on_quote_hook
        # Trigger activation: called with (instrument_key, ltp) before matching, so a trigger that
        # activates on this tick can match on the same snapshot.
        self._trigger_hook = trigger_hook
        self._on_gap_hook = on_gap_hook
        self.session = SessionState()
        self._worker: FeedWorker | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    # ---- routing (sync, testable without a network) ----

    def handle_event(self, ev) -> dict | None:
        if isinstance(ev, StatusEvent):
            self.session.apply_status(ev.segment_status, ev.ts_ms)
            return None
        if isinstance(ev, IndexEvent):
            return None
        if not isinstance(ev, QuoteEvent):
            return None
        if not self.session.matchable:
            return None  # not NORMAL_OPEN: no fills outside continuous trading
        if not is_current_session_quote(ev.exchange_ts_ms, ev.receive_ts_ms):
            return None  # prior-day exchange timestamp: never matched
        if self._marks is not None:
            try:
                self._marks.update(ev.instrument_key, ev.ltp, ev.exchange_ts_ms)
            except Exception:  # noqa: BLE001 - a mark failure must not block matching
                log.exception("mark update failed for %s", ev.instrument_key)
        if self._on_quote_hook is not None:
            try:
                self._on_quote_hook(ev.instrument_key, ev.exchange_ts_ms, ev.ltp, ev.snapshot)
            except Exception:  # noqa: BLE001 - a stop-check failure must not block matching
                log.exception("stop hook failed for %s; matching continues", ev.instrument_key)
        if self._trigger_hook is not None:
            try:
                self._trigger_hook(ev.instrument_key, ev.ltp)
            except Exception:  # noqa: BLE001 - a trigger failure must not block matching
                log.exception("trigger hook failed for %s; matching continues", ev.instrument_key)
        return self._matcher(ev.instrument_key, ev.snapshot)

    def handle_gap(self) -> None:
        """Called when the worker reconnects: every in-progress candle is now incomplete."""
        if self._on_gap_hook is not None:
            for key in list(self._keys):
                self._on_gap_hook(key)

    async def _on_event(self, ev) -> None:
        try:
            self.handle_event(ev)
        except Exception:  # noqa: BLE001 - one bad event must not kill the feed
            log.exception("matching or stop check failed for event; feed continues")

    # ---- lifecycle ----

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._thread_main, name="feed-runner", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5)

    def _thread_main(self) -> None:
        asyncio.run(self._main())

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        # A reconnect means frames were lost: any in-progress candle is incomplete.
        self._worker = FeedWorker(self._token, self._on_event, health=self._health,
                                  on_reconnect=self.handle_gap, recorder=self._recorder)
        await self._worker.subscribe(sorted(self._keys))
        self._ready.set()
        await self._worker.run()

    def add_keys(self, keys: list[str]) -> None:
        """Subscribe more instruments (e.g. a new trade). Safe from any thread."""
        new = [k for k in keys if k not in self._keys]
        self._keys.update(new)
        if new and self._worker is not None and self._loop is not None:
            asyncio.run_coroutine_threadsafe(self._worker.subscribe(new), self._loop)

    def stop(self, timeout: float = 15.0) -> None:
        if self._worker is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self._worker.stop)
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        self._thread = None
