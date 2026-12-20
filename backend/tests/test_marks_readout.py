"""Live marks (fresh LTP only) and the readout endpoint."""

import time
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from app import api
from app.engine import stops as sp
from app.engine.matching import OrderType, Side
from app.feed.marks import MarkBook
from app.store import sell_legs as ss
from app.store import store as st
from tests.conftest import KEY



# ---- MarkBook ----

def test_fresh_mark_returned():
    b = MarkBook(max_age_ms=10_000)
    b.update(KEY, D("1410"), 1_000_000)
    assert b.get(KEY, 1_005_000) == D("1410")


def test_stale_mark_is_none():
    b = MarkBook(max_age_ms=10_000)
    b.update(KEY, D("1410"), 1_000_000)
    assert b.get(KEY, 1_011_000) is None


def test_missing_mark_is_none():
    assert MarkBook().get(KEY, 1_000_000) is None


def test_out_of_order_tick_does_not_move_mark_back():
    b = MarkBook()
    b.update(KEY, D("1410"), 2_000)
    b.update(KEY, D("1390"), 1_000)   # older tick arrives late
    assert b.get(KEY, 2_500) == D("1410")


def test_newer_tick_replaces_mark():
    b = MarkBook()
    b.update(KEY, D("1410"), 1_000)
    b.update(KEY, D("1415"), 2_000)
    assert b.get(KEY, 2_500) == D("1415")


# ---- readout endpoint ----

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api._State, "db_path", tmp_path / "paper.db")
    monkeypatch.setattr(api._State, "token", None)
    monkeypatch.setattr(api._State, "runner", None)
    monkeypatch.setattr(api._State, "marks", MarkBook())
    monkeypatch.setattr(api, "FeedRunner", type("_NoFeed", (), {"__init__": lambda s, *a, **k: None,
                                                                 "start": lambda s: None}))
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000))
    with TestClient(api.app) as c:
        yield c


def _held(client, portfolio="Momentum", qty=10, price="1400.00", stop="1380"):
    pf = next(p for p in client.get("/portfolios").json() if p["name"] == portfolio)
    st_conn = api._conn()
    st.register_instrument(st_conn, KEY, "NSE", "RELIANCE", D("0.05"))
    tid = st.create_trade(st_conn, pf["id"], KEY)
    oid = st.place_order(st_conn, tid, Side.BUY, OrderType.LIMIT, qty, D(price))
    with st._tx(st_conn):
        st_conn.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                        " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)", (oid, tid, "BUY", price, qty, "b", 0, 1, 1, 1))
    if stop:
        ss.set_stop(st_conn, tid, sp.DAILY, D(stop))
    st_conn.close()
    return pf["id"]


def test_readout_values_position_at_fresh_mark(client):
    pid = _held(client)
    api._State.marks.update(KEY, D("1410"), int(time.time() * 1000))
    r = client.get(f"/portfolios/{pid}/readout").json()
    assert D(r["market_value"]) == D("14100")
    assert D(r["equity"]) == D("500100")
    assert r["positions"][0]["mark"] == "1410"
    assert r["unvalued_trades"] == []


def test_readout_marks_position_unvalued_when_no_fresh_mark(client):
    pid = _held(client)
    r = client.get(f"/portfolios/{pid}/readout").json()
    assert r["unvalued_trades"] != []
    assert D(r["market_value"]) == D("0")          # never valued at cost


def test_readout_uses_last_trade_as_close_when_feed_is_stale(client):
    """Feed tick is old (weekend, feed off): the last trade on record is the close and values
    the position. Only no trade at all leaves it unvalued."""
    pid = _held(client)
    api._State.marks.update(KEY, D("1410"), int(time.time() * 1000) - 2 * 86_400_000)
    r = client.get(f"/portfolios/{pid}/readout").json()
    assert r["unvalued_trades"] == []
    assert r["positions"][0]["mark"] == "1410"


def test_readout_reports_gross_running_pnl(client):
    """Running P&L on the open shares: (mark - avg cost) * qty, and the portfolio total."""
    pid = _held(client)                                   # 10 @ 1400
    marks = api._State.marks
    assert marks is not None
    marks.update(KEY, D("1410"), int(time.time() * 1000))
    r = client.get(f"/portfolios/{pid}/readout").json()
    p = r["positions"][0]
    assert D(p["pnl_gross"]) == D("100")
    assert D(p["pnl_pct"]) == D("0.71")
    assert D(r["cost_basis"]) == D("14000")
    assert D(r["unrealised_gross"]) == D("100")


def test_running_pnl_is_gross_only(client):
    """Charges never enter the running figure, and a loss carries a sign."""
    pid = _held(client)
    marks = api._State.marks
    assert marks is not None
    marks.update(KEY, D("1390"), int(time.time() * 1000))
    r = client.get(f"/portfolios/{pid}/readout").json()
    assert D(r["positions"][0]["pnl_gross"]) == D("-100")
    assert D(r["unrealised_gross"]) == D("-100")
    assert D(r["realised_gross"]) == D("0")                # nothing sold


def test_running_pnl_is_none_when_unvalued(client):
    """No mark: no running P&L on the position and none on the portfolio, never a partial sum."""
    pid = _held(client)
    r = client.get(f"/portfolios/{pid}/readout").json()
    assert r["positions"][0]["pnl_gross"] is None
    assert r["positions"][0]["pnl_pct"] is None
    assert r["unrealised_gross"] is None


def test_readout_unknown_portfolio_404(client):
    assert client.get("/portfolios/pf_nope/readout").status_code == 404


def test_readout_has_no_secrets(client, tmp_path):
    pid = _held(client)
    body = client.get(f"/portfolios/{pid}/readout").text
    assert "token" not in body.lower()


def test_runner_quote_updates_mark_book():
    from app.feed.adapter import QuoteEvent, StatusEvent
    from app.feed.runner import FeedRunner
    from app.engine.matching import DepthSnapshot, Level
    from app.feed.freshness import IST_OFFSET_MS
    DAY = 86_400_000
    t0930 = 20_000 * DAY - IST_OFFSET_MS + 9 * 3600_000 + 30 * 60_000
    book = MarkBook(max_age_ms=10**12)
    r = FeedRunner("t" * 40, [KEY], lambda k, s: {}, health=None, marks=book)
    r.handle_event(StatusEvent({"NSE_EQ": "NORMAL_OPEN"}, t0930))
    snap = DepthSnapshot("s", KEY, t0930, t0930, (Level(D("1409"), 5),), (Level(D("1410"), 5),))
    r.handle_event(QuoteEvent(KEY, t0930, t0930, D("1410"), snap))
    assert book.get(KEY, t0930) == D("1410")


def test_runner_marks_failure_does_not_block_matching():
    from app.feed.adapter import QuoteEvent, StatusEvent
    from app.feed.runner import FeedRunner
    from app.engine.matching import DepthSnapshot, Level
    from app.feed.freshness import IST_OFFSET_MS
    DAY = 86_400_000
    t0930 = 20_000 * DAY - IST_OFFSET_MS + 9 * 3600_000 + 30 * 60_000

    class Broken:
        def update(self, *a):
            raise RuntimeError("boom")
    matched = []
    r = FeedRunner("t" * 40, [KEY], lambda k, s: matched.append(k) or {}, health=None, marks=Broken())
    r.handle_event(StatusEvent({"NSE_EQ": "NORMAL_OPEN"}, t0930))
    snap = DepthSnapshot("s", KEY, t0930, t0930, (Level(D("1409"), 5),), (Level(D("1410"), 5),))
    r.handle_event(QuoteEvent(KEY, t0930, t0930, D("1410"), snap))
    assert matched == [KEY]
