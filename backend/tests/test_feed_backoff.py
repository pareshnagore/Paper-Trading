"""Reconnect backoff: a silent socket must not reset it; a live one must.

Regression for 23 Nov 2026: after 15:15 the feed opened sockets that delivered ~2 frames each,
and the backoff reset on every connect, so reconnects ran every ~11 s instead of growing.
"""

import asyncio
import base64
import json
from pathlib import Path

import pytest

from app.feed import worker as w


def _one_real_frame() -> bytes:
    """The first frame of the recorded fixture, which the protobuf adapter accepts."""
    from tests import test_feed as tf
    raw, _ = next(tf._frames())
    return raw



class _FakeWS:
    def __init__(self, frames):
        self._frames = list(frames)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def recv(self):
        if self._frames:
            return self._frames.pop(0)
        # silent: no more frames; the heartbeat ends the connection. Wait on a future bound to
        # the running loop (an Event made outside the loop cannot be awaited here).
        await asyncio.get_running_loop().create_future()


def _run_worker(monkeypatch, connections, sleeps, max_attempts):
    """connections: list of frame lists, one per connect attempt. Records backoff sleeps."""
    attempts = {"n": 0}

    monkeypatch.setattr(w, "authorize", lambda token: "wss://fake")
    monkeypatch.setattr(w.mh, "in_session", lambda dt: True)

    class _Connect:
        def __init__(self, uri, **kw):
            self._i = attempts["n"]
            attempts["n"] += 1

        async def __aenter__(self):
            if self._i >= len(connections):
                raise RuntimeError("stop test")  # end the loop after the scripted connections
            return _FakeWS(connections[self._i])

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(w.websockets, "connect", _Connect)

    async def fake_sleep(s):
        sleeps.append(s)
        if attempts["n"] > max_attempts:
            raise asyncio.CancelledError()

    # Patch only the worker's backoff sleep: a proxy over the real asyncio that overrides sleep.
    class _AsyncioProxy:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        @staticmethod
        async def sleep(delay, result=None):
            return await fake_sleep(delay)

    monkeypatch.setattr(w, "asyncio", _AsyncioProxy())

    async def noop(ev):
        return None

    worker = w.FeedWorker("t" * 40, noop)
    worker.heartbeat_s = 0.05
    worker._keys = set()

    async def go():
        try:
            await worker.run()
        except (asyncio.CancelledError, RuntimeError):
            pass

    asyncio.run(go())


def test_silent_connections_grow_backoff(monkeypatch):
    sleeps = []
    _run_worker(monkeypatch, connections=[[], [], [], []], sleeps=sleeps, max_attempts=3)
    # Every connection is silent: backoff must double, not reset to 1.0 each time.
    assert len(sleeps) >= 3
    assert sleeps[0] == w.BACKOFF_START_S
    assert sleeps[1] > sleeps[0] and sleeps[2] > sleeps[1]


def test_live_connection_resets_backoff(monkeypatch):
    sleeps = []
    # first socket: silent; second: delivers a frame, then goes silent; third: silent.
    _run_worker(monkeypatch, connections=[[], [_one_real_frame()], []], sleeps=sleeps, max_attempts=3)
    assert len(sleeps) >= 3
    assert sleeps[0] == w.BACKOFF_START_S
    # After the live connection (frame seen), the next backoff starts from the minimum again.
    assert sleeps[2] == w.BACKOFF_START_S
