"""Worker reconnect and heartbeat tests, with a fake websocket (no network)."""

import asyncio

import pytest

from app.feed import worker as wk


class SilentWS:
    """Connects, then never yields a frame (dead socket)."""
    async def recv(self):
        await asyncio.sleep(3600)

    async def send(self, msg):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class OneFrameThenSilentWS(SilentWS):
    def __init__(self):
        self._sent = False

    async def recv(self):
        if not self._sent:
            self._sent = True
            return b""  # unparseable/empty frame: counts as traffic, parse_frame returns []
        await asyncio.sleep(3600)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    # Reconnect/heartbeat tests assume the session is open; the gate is tested in test_market_hours.py.
    from datetime import datetime, timedelta
    monkeypatch.setattr(wk.mh, "in_session", lambda dt: True)
    monkeypatch.setattr(wk.mh, "session_close", lambda dt: dt + timedelta(hours=1))
    monkeypatch.setattr(wk, "authorize", lambda token: "wss://fake")
    monkeypatch.setattr(wk, "BACKOFF_START_S", 0.01)
    monkeypatch.setattr(wk, "BACKOFF_MAX_S", 0.02)


def test_heartbeat_timeout_forces_reconnect(monkeypatch):
    attempts = []

    def fake_connect(uri, **kw):
        attempts.append(uri)
        return SilentWS()

    monkeypatch.setattr(wk.websockets, "connect", fake_connect)

    async def scenario():
        w = wk.FeedWorker("t", on_event=lambda e: asyncio.sleep(0))
        w.heartbeat_s = 0.05
        task = asyncio.create_task(w.run())
        await asyncio.sleep(0.4)
        w.stop()
        await asyncio.wait_for(task, timeout=2)
        return w

    w = asyncio.run(scenario())
    assert w.heartbeat_timeouts >= 2
    assert len(attempts) >= 3
    assert w.reconnects >= 2


def test_frames_reset_nothing_and_do_not_trigger_heartbeat(monkeypatch):
    monkeypatch.setattr(wk.websockets, "connect", lambda uri, **kw: OneFrameThenSilentWS())

    async def scenario():
        w = wk.FeedWorker("t", on_event=lambda e: asyncio.sleep(0))
        w.heartbeat_s = 0.2
        task = asyncio.create_task(w.run())
        await asyncio.sleep(0.1)  # first frame arrived, well inside heartbeat window
        assert w.heartbeat_timeouts == 0
        assert w.last_receive_ms is not None
        w.stop()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(scenario())


def test_stop_ends_run_cleanly(monkeypatch):
    monkeypatch.setattr(wk.websockets, "connect", lambda uri, **kw: SilentWS())

    async def scenario():
        w = wk.FeedWorker("t", on_event=lambda e: asyncio.sleep(0))
        w.heartbeat_s = 0.05
        task = asyncio.create_task(w.run())
        await asyncio.sleep(0.1)
        w.stop()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(scenario())  # must not hang


def test_no_connection_outside_session(monkeypatch):
    # Connection gate: outside the window the worker must not authorize or open a socket.
    monkeypatch.setattr(wk.mh, "in_session", lambda dt: False)
    authorized = []
    monkeypatch.setattr(wk, "authorize", lambda token: authorized.append(token) or "wss://fake")
    monkeypatch.setattr(wk.websockets, "connect", lambda uri, **kw: SilentWS())

    async def scenario():
        w = wk.FeedWorker("t", on_event=lambda e: asyncio.sleep(0))
        task = asyncio.create_task(w.run())
        await asyncio.sleep(0.1)
        assert w.connected is False
        w.stop()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(scenario())
    assert authorized == []  # never reached the authorize call
