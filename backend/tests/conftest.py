"""Shared fixtures and constants for the backend tests.

Everything here was copied into a dozen test modules before: the instrument every test trades,
an empty store with that instrument registered, the depth-snapshot request body, and the API
client running against a temporary database with the feed stubbed out.

A module can still define its own fixture of the same name to specialise it (test_feed_freshness
and test_marks_readout do, because they control freshness by hand).
"""

import time
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import api
from app.store import store as st

D = Decimal

# The instrument used by most tests: RELIANCE on NSE.
KEY = "NSE_EQ|INE002A01018"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api._State, "db_path", tmp_path / "paper.db")
    monkeypatch.setattr(api._State, "token", None)
    monkeypatch.setattr(api._State, "runner", None)

    # Never open a real feed connection in tests: the runner is replaced by a stub.
    class _NoFeed:
        def __init__(self, *a, **k):
            pass

        def start(self):
            pass

    monkeypatch.setattr(api, "FeedRunner", _NoFeed)
    # Feed is alive for these tests; freshness gate has its own tests in test_feed_freshness.py.
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000))
    api.reset_match_failures()  # the match-failure registry outlives a test in a shared process
    with TestClient(api.app) as c:  # runs startup -> creates the portfolios
        yield c


@pytest.fixture()
def conn(tmp_path):
    """An empty store with the test instrument registered."""
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


def _depth_body(snap):
    """The request body that posts a DepthSnapshot to /snapshots/{instrument_key}."""
    return {
        "snapshot_id": snap.snapshot_id,
        "exchange_ts_ms": snap.exchange_ts_ms,
        "receive_ts_ms": snap.receive_ts_ms,
        "bids": [(str(l.price), l.qty) for l in snap.bids],
        "asks": [(str(l.price), l.qty) for l in snap.asks],
    }
