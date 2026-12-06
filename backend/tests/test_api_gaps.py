"""API gap tests: bracket stop on entry, stop change, cancel, alerts.

Uses the real RELIANCE snapshot from test_matching as the fill source, as test_api.py does.
"""

from decimal import Decimal

import time

import pytest

from app import api
from app.engine import stop_eval as ev
from app.engine import stops as sp
from app.store import sell_legs as ss
from tests.test_api import KEY, _depth_body, client  # noqa: F401  (fixture)
from tests.test_matching import RELIANCE_1442


def _trade(client, portfolio="Momentum"):
    return client.post("/trades", json={"portfolio": portfolio, "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _fill_position(client, trade, qty=100, limit="1400"):
    """Buy at a limit that crosses the real RELIANCE book, so the position opens fully."""
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": qty, "limit_price": limit}).json()["order_id"]
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    assert client.get(f"/orders/{oid}").json()["status"] == "FILLED"
    return oid


def _db(client):
    return api._conn()


# ---------- bracket stop on entry ----------

def test_bracket_buy_stores_order_and_stop_together(client):
    trade = _trade(client)
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1400",
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1380"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["protection"]["state"] == "PENDING_ENTRY"
    c = _db(client)
    assert c.execute("SELECT COUNT(*) FROM orders WHERE trade_id=?", (trade,)).fetchone()[0] == 1
    assert c.execute("SELECT trigger_price FROM pending_stops WHERE trade_id=?", (trade,)).fetchone()[0] == "1380"


def test_bracket_stop_above_limit_refused_and_nothing_stored(client):
    trade = _trade(client)
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1400",
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1420"}})
    assert r.status_code == 422 and "below" in r.json()["detail"]
    c = _db(client)
    assert c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM pending_stops").fetchone()[0] == 0


def test_bracket_stop_on_sell_refused(client):
    trade = _trade(client)
    _fill_position(client, trade)
    r = client.post("/orders", json={"trade_id": trade, "side": "SELL", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1400",
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1380"}})
    assert r.status_code == 422 and "its own request" in r.json()["detail"]


def test_bracket_market_buy_needs_planned_entry(client):
    trade = _trade(client)
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "MARKET",
                                     "qty": 10,
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1380"}})
    assert r.status_code == 422
    assert _db(client).execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_stop_rejected_after_order_is_rolled_back(client, monkeypatch):
    """If the stop write fails after the order is stored, the order is cancelled, not left live."""
    trade = _trade(client)

    def boom(*a, **k):
        raise sp.StopError("simulated failure")
    monkeypatch.setattr(api.sell_legs, "set_stop", boom)
    r = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1400",
                                     "stop": {"kind": "INTRADAY_HARD", "stop_price": "1380"}})
    assert r.status_code == 422 and "order cancelled" in r.json()["detail"]
    row = _db(client).execute("SELECT status, reason FROM orders").fetchone()
    assert row["status"] == "CANCELLED" and row["reason"] == "USER_CANCELLED"


# ---------- stop change ----------

def test_stop_change_creates_new_version_and_supersedes(client):
    trade = _trade(client)
    _fill_position(client, trade)
    r1 = client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    assert r1.status_code == 200 and r1.json()["state"] == "ORDER"
    first = r1.json()["order_id"]
    r2 = client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1420"})
    assert r2.status_code == 200  # later move above cost allowed
    c = _db(client)
    old = c.execute("SELECT status, reason FROM orders WHERE id=?", (first,)).fetchone()
    assert old[0] == "CANCELLED" and old[1] == "STOP_REPLACED"


def test_first_stop_above_cost_refused(client):
    trade = _trade(client)
    _fill_position(client, trade)
    r = client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1420"})
    assert r.status_code == 422 and "below average cost" in r.json()["detail"]


def test_stop_change_without_position_or_entry_refused(client):
    trade = _trade(client)
    r = client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1380"})
    assert r.status_code == 422


def test_stop_change_bad_kind_rejected_by_schema(client):
    trade = _trade(client)
    _fill_position(client, trade)
    r = client.post(f"/trades/{trade}/stops", json={"kind": "NOPE", "stop_price": "1300"})
    assert r.status_code == 422  # pydantic literal check


def test_stop_change_unknown_trade_404(client):
    r = client.post("/trades/tr_missing/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    assert r.status_code == 404


def test_stop_change_bad_decimal_400(client):
    trade = _trade(client)
    _fill_position(client, trade)
    r = client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "abc"})
    assert r.status_code == 400


# ---------- cancel ----------

def test_cancel_pending_order(client):
    trade = _trade(client)
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 10, "limit_price": "1300"}).json()["order_id"]
    r = client.post(f"/orders/{oid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    o = client.get(f"/orders/{oid}").json()
    assert o["status"] == "CANCELLED" and o["reason"] == "USER_CANCELLED"


def test_cancel_twice_is_409(client):
    trade = _trade(client)
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 10, "limit_price": "1300"}).json()["order_id"]
    client.post(f"/orders/{oid}/cancel")
    assert client.post(f"/orders/{oid}/cancel").status_code == 409


def test_cancel_unknown_order_404(client):
    assert client.post("/orders/or_nope/cancel").status_code == 404


def test_cancel_keeps_partial_fill(client):
    trade = _trade(client)
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 300, "limit_price": "1400"}).json()["order_id"]
    thin_book = {"snapshot_id": "thin-buy-1", "exchange_ts_ms": 1_800_000_000_000,
                 "receive_ts_ms": 1_800_000_000_000,
                 "bids": [["1360", 500]], "asks": [["1370", 100]]}
    client.post(f"/snapshots/{KEY}", json=thin_book)
    filled = client.get(f"/orders/{oid}").json()["filled_qty"]
    assert filled == 100
    r = client.post(f"/orders/{oid}/cancel").json()
    assert r["filled_qty"] == 100
    assert client.get(f"/orders/{oid}").json()["status"] == "CANCELLED"
    assert client.get(f"/trades/{trade}").json()["open_qty"] == 100


def test_cancel_frees_reserved_cash(client):
    trade = _trade(client)
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 300, "limit_price": "1000"}).json()["order_id"]
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    assert float(pf["reserved_cash"]) == pytest.approx(300000)
    client.post(f"/orders/{oid}/cancel")
    pf = [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]
    assert float(pf["reserved_cash"]) == 0


# ---------- alerts ----------

def test_alerts_empty_on_fresh_db(client):
    body = client.get("/alerts").json()
    assert body["no_book_exits"] == [] and body["pending_eod_confirmation"] == []
    assert body["unfilled_remainders"] == []


def test_user_cancel_is_not_an_alert(client):
    trade = _trade(client)
    oid = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                       "qty": 10, "limit_price": "1300"}).json()["order_id"]
    client.post(f"/orders/{oid}/cancel")
    assert client.get("/alerts").json()["unfilled_remainders"] == []


def test_no_book_exit_appears_in_alerts(client):
    trade = _trade(client)
    _fill_position(client, trade)
    client.post(f"/trades/{trade}/stops", json={"kind": "INTRADAY_HARD", "stop_price": "1300"})
    c = _db(client)
    ev.evaluate_intraday(c, KEY, Decimal("1290"), None, 1_800_000_000_000)  # fires, no book yet
    a = client.get("/alerts").json()["no_book_exits"]
    assert len(a) == 1 and a[0]["trade_id"] == trade and a[0]["sl_kind"] == "INTRADAY_HARD"


def test_unfilled_market_exit_appears_in_alerts(client):
    trade = _trade(client)
    _fill_position(client, trade, qty=100)
    thin_book = {"snapshot_id": "thin-1", "exchange_ts_ms": 1_800_000_000_000,
                 "receive_ts_ms": 1_800_000_000_000,
                 "bids": [["1360", 30]], "asks": [["1370", 500]]}
    client.post("/orders", json={"trade_id": trade, "side": "SELL", "order_type": "MARKET",
                                 "qty": 100, "validity": "DAY"})
    client.post(f"/snapshots/{KEY}", json=thin_book)
    unfilled = client.get("/alerts").json()["unfilled_remainders"]
    assert len(unfilled) == 1
    assert unfilled[0]["qty"] == 100 and unfilled[0]["filled_qty"] == 30


def test_list_orders_by_trade_and_portfolio(client):
    trade = _trade(client)
    a = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 10, "limit_price": "1300"}).json()["order_id"]
    b = client.post("/orders", json={"trade_id": trade, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 20, "limit_price": "1290"}).json()["order_id"]
    by_trade = client.get(f"/orders?trade_id={trade}").json()
    assert {o["id"] for o in by_trade} == {a, b}
    other = _trade(client, portfolio="Value")
    by_pf = client.get("/orders?portfolio_id=" + _pf_id(client, "Momentum")).json()
    assert {o["id"] for o in by_pf} == {a, b}
    assert client.get(f"/orders?trade_id={other}").json() == []


def test_list_orders_requires_a_filter(client):
    assert client.get("/orders").status_code == 400


def _pf_id(client, name):
    return [p for p in client.get("/portfolios").json() if p["name"] == name][0]["id"]


def test_new_token_replaces_runner(client, monkeypatch):
    """A second token (next morning) must restart the feed with that token, not keep the old one."""
    started = []

    class _Rec:
        def __init__(self, token, *a, **k):
            self.token = token
            started.append(token)
        def start(self): pass
        def stop(self): pass
    monkeypatch.setattr(api, "FeedRunner", _Rec)
    t1, t2 = "a" * 40, "b" * 40
    client.post("/session/token", json={"token": t1})
    client.post("/session/token", json={"token": t2})
    assert started == [t1, t2]
    assert api._State.runner.token == t2


def test_trades_list_shows_open_qty(client):
    trade = _trade(client)
    _fill_position(client, trade, qty=100)
    rows = client.get("/trades?portfolio_id=" + _pf_id(client, "Momentum")).json()
    assert len(rows) == 1 and rows[0]["trade_id"] == trade and rows[0]["open_qty"] == 100


def test_watchlist_lists_keys(client):
    keys = [w["instrument_key"] for w in client.get("/watchlist").json()]
    assert "NSE_EQ|INE002A01018" in keys and len(keys) == 10


def test_feed_status_before_and_after_token(client, monkeypatch):
    s = client.get("/feed/status").json()
    assert s["runner_running"] is False and s["token_set"] is False
    class _Stub:
        def __init__(self, *a, **k): pass
        def start(self): pass
        def stop(self): pass
    monkeypatch.setattr(api, "FeedRunner", _Stub)
    client.post("/session/token", json={"token": "c" * 40})
    s = client.get("/feed/status").json()
    assert s["runner_running"] is True and s["token_set"] is True


# ---------- token check and watchlists ----------

def test_session_check_without_token(client):
    r = client.get("/session/check").json()
    assert r == {"token_set": False, "upstox_ok": False, "reason": "no token set"}


def test_session_check_reports_upstox_result_not_token(client, monkeypatch):
    from app.feed import upstox_rest
    monkeypatch.setattr(api, "FeedRunner", type("S", (), {"__init__": lambda s, *a, **k: None,
                                                        "start": lambda s: None,
                                                        "stop": lambda s: None}))
    monkeypatch.setattr(upstox_rest, "check_token", lambda t: {"ok": True, "user_type": "individual"})
    tok = "d" * 40
    client.post("/session/token", json={"token": tok})
    r = client.get("/session/check")
    assert r.json()["upstox_ok"] is True and tok not in r.text


def test_session_check_reports_rejected_token(client, monkeypatch):
    from app.feed import upstox_rest
    monkeypatch.setattr(api, "FeedRunner", type("S", (), {"__init__": lambda s, *a, **k: None,
                                                        "start": lambda s: None,
                                                        "stop": lambda s: None}))
    def reject(t):
        raise upstox_rest.UpstoxError(401, "token rejected by Upstox (expired or invalid)")
    monkeypatch.setattr(upstox_rest, "check_token", reject)
    client.post("/session/token", json={"token": "e" * 40})
    r = client.get("/session/check").json()
    assert r["upstox_ok"] is False and r["upstox_status"] == 401


def test_four_named_watchlists_created(client):
    names = [w["name"] for w in client.get("/watchlists").json()]
    assert names == ["Momentum", "Value", "Swing", "Volume"]


def test_add_and_remove_symbol(client):
    r = client.post("/watchlists/Momentum/items", json={"symbol": "reliance"})
    assert r.status_code == 200 and r.json()["symbol"] == "RELIANCE"
    assert r.json()["instrument_key"] == "NSE_EQ|INE002A01018"
    items = [i["symbol"] for w in client.get("/watchlists").json() if w["name"] == "Momentum"
             for i in w["items"]]
    assert items == ["RELIANCE"]
    assert client.delete("/watchlists/Momentum/items/RELIANCE").status_code == 200
    assert client.delete("/watchlists/Momentum/items/RELIANCE").status_code == 404


def test_unknown_symbol_refused(client):
    r = client.post("/watchlists/Value/items", json={"symbol": "NOTAREALSYMBOL"})
    assert r.status_code == 404


def test_unknown_watchlist_refused(client):
    assert client.post("/watchlists/Nope/items", json={"symbol": "TCS"}).status_code == 404


def test_same_symbol_in_two_lists_is_allowed(client):
    client.post("/watchlists/Momentum/items", json={"symbol": "TCS"})
    client.post("/watchlists/Swing/items", json={"symbol": "TCS"})
    lists = {w["name"]: [i["symbol"] for i in w["items"]] for w in client.get("/watchlists").json()}
    assert lists["Momentum"] == ["TCS"] and lists["Swing"] == ["TCS"]


def test_quotes_without_token_return_no_price(client):
    """No token and no feed: the row exists but has no price. Nothing is invented."""
    client.post("/watchlists/Momentum/items", json={"symbol": "TCS"})
    r = client.get("/watchlists/Momentum/quotes")
    assert r.status_code == 200
    row = [q for q in r.json()["quotes"] if q["symbol"] == "TCS"][0]
    assert row["ltp"] is None and row["price_status"] is None


def test_quotes_return_ltp_per_symbol(client, monkeypatch):
    from app.feed import upstox_rest
    monkeypatch.setattr(api, "FeedRunner", type("S", (), {"__init__": lambda s, *a, **k: None,
                                                        "start": lambda s: None,
                                                        "stop": lambda s: None}))
    seen = {}
    def fake_quotes(token, keys):
        seen["keys"] = keys
        return {"NSE_EQ|INE467B01029": {"ltp": "3500.5", "prev_close": "3400", "change": "100.5",
                                        "change_pct": "2.96", "last_trade_ms": int(time.time() * 1000)}}
    monkeypatch.setattr(upstox_rest, "quotes", fake_quotes)
    client.post("/session/token", json={"token": "f" * 40})
    client.post("/watchlists/Value/items", json={"symbol": "TCS"})
    client.post("/watchlists/Value/items", json={"symbol": "INFY"})
    q = client.get("/watchlists/Value/quotes").json()
    by = {x["symbol"]: x for x in q["quotes"]}
    assert by["TCS"]["ltp"] == "3500.5" and by["TCS"]["change"] == "100.5"
    assert by["INFY"]["ltp"] is None and by["INFY"]["change"] is None  # missing -> None, not a substitute
    assert set(seen["keys"]) == {"NSE_EQ|INE467B01029", "NSE_EQ|INE009A01021"}


def test_quotes_surface_upstox_rejection(client, monkeypatch):
    from app.feed import upstox_rest
    monkeypatch.setattr(api, "FeedRunner", type("S", (), {"__init__": lambda s, *a, **k: None,
                                                        "start": lambda s: None,
                                                        "stop": lambda s: None}))
    def reject(token, keys):
        raise upstox_rest.UpstoxError(401, "token rejected by Upstox (expired or invalid)")
    monkeypatch.setattr(upstox_rest, "quotes", reject)
    client.post("/session/token", json={"token": "g" * 40})
    client.post("/watchlists/Swing/items", json={"symbol": "TCS"})
    r = client.get("/watchlists/Swing/quotes")
    assert r.status_code == 401 and "rejected" in r.json()["detail"]


def test_change_arithmetic_from_full_quote():
    from app.feed import upstox_rest as u
    body = {"data": {"NSE_EQ:TCS": {"instrument_token": "NSE_EQ|INE467B01029",
                                    "last_price": 3500.5, "net_change": 100.5,
                                    "ohlc": {"close": 3500.5}}}}
    orig = u._get
    u._get = lambda url, token, params=None: body
    try:
        out = u.quotes("t" * 40, ["NSE_EQ|INE467B01029"])
    finally:
        u._get = orig
    row = out["NSE_EQ|INE467B01029"]
    assert row["ltp"] == "3500.5" and row["prev_close"] == "3400.0"
    assert row["change"] == "100.5" and row["change_pct"] == "2.96"


def test_intraday_ohlc_close_equal_to_ltp_does_not_zero_the_change():
    """Regression: during the session ohlc.close == last_price; change must still come from net_change."""
    from app.feed import upstox_rest as u
    body = {"data": {"NSE_EQ:TCS": {"instrument_token": "NSE_EQ|INE467B01029",
                                    "last_price": 3500.5, "net_change": -50.0,
                                    "ohlc": {"close": 3500.5}}}}
    orig = u._get
    u._get = lambda url, token, params=None: body
    try:
        row = u.quotes("t" * 40, ["NSE_EQ|INE467B01029"])["NSE_EQ|INE467B01029"]
    finally:
        u._get = orig
    assert row["change"] == "-50.0" and row["prev_close"] == "3550.5"


def test_change_is_none_without_previous_close():
    from app.feed import upstox_rest as u
    body = {"data": {"NSE_EQ:TCS": {"instrument_token": "NSE_EQ|INE467B01029",
                                    "last_price": 3500.5, "ohlc": {}}}}
    orig = u._get
    u._get = lambda url, token, params=None: body
    try:
        row = u.quotes("t" * 40, ["NSE_EQ|INE467B01029"])["NSE_EQ|INE467B01029"]
    finally:
        u._get = orig
    assert row["ltp"] == "3500.5" and row["change"] is None and row["change_pct"] is None


def test_token_starts_recording_and_status_shows_it(client, monkeypatch, tmp_path):
    """A feed start writes frames to a recording file; /feed/status reports it."""
    from app.feed import recorder as rec_mod
    monkeypatch.setattr(api, "RECORDINGS_DIR", tmp_path)
    seen = {}

    class _Stub:
        def __init__(self, token, keys, matcher, health, on_quote_hook=None, on_gap_hook=None,
                     marks=None, recorder=None, trigger_hook=None):
            seen["recorder"] = recorder
        def start(self):
            seen["recorder"].write(b'{"type":"x"}', 1_700_000_000_000)
        def stop(self): pass
    monkeypatch.setattr(api, "FeedRunner", _Stub)
    client.post("/session/token", json={"token": "h" * 40})
    st = client.get("/feed/status").json()
    assert st["recording"] is not None and st["recording"]["frames"] == 1
    assert st["recording"]["file"].endswith(".jsonl")
    frames = list(rec_mod.read_frames(tmp_path / st["recording"]["file"]))
    assert frames == [(b'{"type":"x"}', 1_700_000_000_000)]


def test_trades_list_closed_fields_and_newest_exit_first(client):
    t1 = _trade(client)
    _fill_position(client, t1, qty=100)
    client.post(f"/trades/{t1}/exit-all")  # manual exit, closes t1
    t2 = _trade(client)
    _fill_position(client, t2, qty=50)
    client.post(f"/trades/{t2}/exit-all")  # manual exit, closes t2 later
    pid = _pf_id(client, "Momentum")
    rows = client.get("/trades?portfolio_id=" + pid).json()
    closed = [r for r in rows if r["status"] == "CLOSED"]
    assert [r["trade_id"] for r in closed] == [t2, t1]  # newest exit first
    assert all(r["exit_how"] == "MANUAL" and r["closed_at_ms"] for r in closed)
    assert all(r["open_qty"] == 0 for r in closed)
