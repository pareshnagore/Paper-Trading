import asyncio
import json

from app import api


def test_watcher_applies_token_then_stops_cleanly(tmp_path, monkeypatch):
    p = tmp_path / "upstox_access_token.json"
    p.write_text(json.dumps({"access_token": "tok-watch",
                             "expires_at": 4_000_000_000_000}), encoding="utf-8")
    applied = []
    monkeypatch.setattr(api, "_apply_token", lambda t: (applied.append(t), setattr(api._State, "token", t)))
    monkeypatch.setattr(api._State, "token", None)
    monkeypatch.setattr(api, "TOKEN_POLL_S", 0.01)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(api._watch_token_file(p, stop))
        await asyncio.sleep(0.1)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(run())
    assert applied == ["tok-watch"]


def test_watcher_survives_a_missing_file(tmp_path, monkeypatch):
    applied = []
    monkeypatch.setattr(api, "_apply_token", lambda t: applied.append(t))
    monkeypatch.setattr(api, "TOKEN_POLL_S", 0.01)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(api._watch_token_file(tmp_path / "missing.json", stop))
        await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, timeout=2)

    asyncio.run(run())
    assert applied == []
