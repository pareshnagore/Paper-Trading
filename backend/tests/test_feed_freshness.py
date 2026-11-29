"""Feed-level freshness gate: pure logic plus the API boundary (fail closed)."""

import time

import pytest
from fastapi.testclient import TestClient

from app import api
from app.feed.freshness import FEED_MAX_AGE_MS, FEED_STALE, feed_is_stale
from tests.test_api import KEY, _depth_body
from tests.test_matching import RELIANCE_1442

NOW = 1_800_000_000_000


def test_fresh_frame_is_not_stale():
    assert not feed_is_stale(NOW - 1_000, NOW)


def test_exactly_at_limit_is_not_stale():
    assert not feed_is_stale(NOW - FEED_MAX_AGE_MS, NOW)


def test_one_ms_over_limit_is_stale():
    assert feed_is_stale(NOW - FEED_MAX_AGE_MS - 1, NOW)


def test_no_frame_yet_is_stale_fail_closed():
    assert feed_is_stale(None, NOW)


def test_limit_is_10s_provisional():
    # Tied to worker.HEARTBEAT_S (provisional). Change both together.
    from app.feed.worker import HEARTBEAT_S
    assert FEED_MAX_AGE_MS == int(HEARTBEAT_S * 1000)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api._State, "db_path", tmp_path / "paper.db")
    monkeypatch.setattr(api._State, "token", None)
    with TestClient(api.app) as c:
        yield c


def _trade_with_order(client):
    pid = client.get("/portfolios").json()[0]["id"]  # any portfolio
    tid = client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                       "symbol": "RELIANCE"}).json()["trade_id"]
    oid = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 1, "limit_price": "1500.00"}).json()["order_id"]
    return oid


def test_stale_feed_refuses_matching_at_api_boundary(client, monkeypatch):
    oid = _trade_with_order(client)
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000) - 60_000)
    r = client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442)).json()
    assert r["refused"] == FEED_STALE
    assert r["orders_checked"] == 0
    assert client.get(f"/orders/{oid}").json()["status"] == "PENDING"  # not matched, not cancelled


def test_no_feed_heartbeat_refuses_matching(client, monkeypatch):
    _trade_with_order(client)
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", None)
    r = client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442)).json()
    assert r["refused"] == FEED_STALE


def test_fresh_feed_allows_matching(client, monkeypatch):
    _trade_with_order(client)
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000))
    r = client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442)).json()
    assert "refused" not in r
    assert r["orders_checked"] == 1
