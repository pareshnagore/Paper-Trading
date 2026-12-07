"""Buy order edits (Limit <-> Trigger), trade status/P&L derived from executions, and repair."""

from decimal import Decimal as D

from app import api
from app.engine.matching import OrderType, Side
from app.store import ledger
from app.store import store as st
from tests.conftest import KEY, _depth_body
from tests.test_matching import RELIANCE_1442


def _trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def _limit_buy(client, tid, qty=5, limit="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": limit})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


def _momentum(client):
    return [p for p in client.get("/portfolios").json() if p["name"] == "Momentum"][0]


def _reserved(client):
    return D(_momentum(client)["reserved_cash"])


def _summary(client):
    return client.get(f"/portfolios/{_momentum(client)['id']}/summary").json()


# ---------- trade status and realised P&L ----------

def test_trade_is_open_after_fill(client):
    tid = _trade(client)
    _limit_buy(client, tid, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    t = client.get(f"/trades/{tid}").json()
    assert t["open_qty"] == 5 and t["avg_cost"] == "1367.8000"


def test_exit_all_closes_trade_and_books_realised_pnl(client):
    tid = _trade(client)
    _limit_buy(client, tid, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    r = client.post(f"/trades/{tid}/exit-all")
    assert r.status_code == 200, r.text
    # bought 5 @ 1367.8 (best ask), sold 5 @ 1367.7 (best bid): realised (1367.7-1367.8)*5 = -0.50
    s = _summary(client)
    assert D(s["realised_gross"]) == D("-0.50")
    assert D(s["total_pnl_gross"]) == D("-0.50") and s["positions"] == 0
    # Trade state is written by the store, not only derived on read.
    c = api._conn()
    try:
        row = c.execute("SELECT status, open_qty, closed_at_ms, realized_gross FROM trades WHERE id=?",
                        (tid,)).fetchone()
    finally:
        c.close()
    assert row["status"] == "CLOSED" and row["open_qty"] == 0 and row["closed_at_ms"] is not None
    assert D(row["realized_gross"]) == D("-0.50")


def test_reentry_reopens_trade_without_double_counting_realised(client):
    tid = _trade(client)
    _limit_buy(client, tid, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    client.post(f"/trades/{tid}/exit-all")
    _limit_buy(client, tid, qty=5)  # second entry on the same trade
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    t = client.get(f"/trades/{tid}").json()
    assert t["open_qty"] == 5
    assert D(_summary(client)["realised_gross"]) == D("-0.50")  # not counted twice


def test_pnl_is_zero_when_nothing_traded(client):
    _trade(client)  # never filled
    s = _summary(client)
    assert D(s["realised_gross"]) == D("0") and s["positions"] == 0


# ---------- moving-average cost (store-level) ----------

def _ledger_db(tmp_path):
    c = st.connect(tmp_path / "ledger.db")
    pid = st.create_portfolio(c, "P", D("1000000"))
    st.register_instrument(c, "NSE_EQ|X", "NSE", "X", D("0.05"))
    tid = st.create_trade(c, pid, "NSE_EQ|X")
    return c, tid


def _exec(c, tid, side, price, qty):
    oid = st.place_order(c, tid, side, OrderType.LIMIT, qty, D(price))
    c.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
              " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (oid, tid, side.value, price, qty, f"s-{oid}", 0, 0, 0, 1))


def test_moving_average_after_partial_sell_and_reentry(tmp_path):
    c, tid = _ledger_db(tmp_path)
    _exec(c, tid, Side.BUY, "100", 10)
    _exec(c, tid, Side.SELL, "120", 5)   # realises (120-100)*5 = 100, average stays 100
    _exec(c, tid, Side.BUY, "200", 10)   # moving average: (5*100 + 10*200) / 15
    open_q, avg, realised, closed = ledger.trade_book(c, tid)
    assert open_q == 15 and avg == D("166.6667") and realised == D("100") and closed is None


def test_sell_to_zero_sets_closed_time(tmp_path):
    c, tid = _ledger_db(tmp_path)
    _exec(c, tid, Side.BUY, "100", 10)
    _exec(c, tid, Side.SELL, "90", 10)
    open_q, avg, realised, closed = ledger.trade_book(c, tid)
    assert open_q == 0 and avg is None and realised == D("-100") and closed is not None


# ---------- one-time repair of stale trade rows ----------

def test_startup_repairs_stale_trade_rows(tmp_path):
    c, tid = _ledger_db(tmp_path)
    _exec(c, tid, Side.BUY, "100", 10)
    st.sync_trade(c, tid)
    # Simulate the old build: fills exist but the cached columns were never written.
    c.execute("UPDATE trades SET status='PENDING', open_qty=0, realized_gross='0' WHERE id=?", (tid,))
    c.execute("DELETE FROM schema_meta WHERE key='trade_status_synced'")
    c.close()
    st.reset_schema_cache()
    c2 = st.connect(tmp_path / "ledger.db")
    row = c2.execute("SELECT status, open_qty, avg_cost FROM trades WHERE id=?", (tid,)).fetchone()
    assert row["status"] == "OPEN" and row["open_qty"] == 10 and D(row["avg_cost"]) == D("100")


# ---------- buy order edits ----------

def test_limit_buy_turns_into_trigger_and_releases_cash(client):
    tid = _trade(client)
    oid = _limit_buy(client, tid, qty=10, limit="1000")
    assert _reserved(client) == D("10000")
    r = client.patch(f"/orders/{oid}", json={"qty": 10, "limit_price": "1000", "validity": "GTC",
                                             "kind": "TRIGGER", "trigger_price": "990"})
    assert r.status_code == 200, r.text
    assert client.get(f"/orders/{oid}").json()["status"] == "WAITING_TRIGGER"
    assert _reserved(client) == D("0")  # a waiting trigger reserves no cash


def test_trigger_turns_into_limit_and_reserves_cash(client):
    tid = _trade(client)
    oid = client.post("/orders/trigger", json={"trade_id": tid, "qty": 10, "limit_price": "1000",
                                               "trigger_price": "990", "validity": "GTC"}).json()["order_id"]
    assert _reserved(client) == D("0")
    r = client.patch(f"/orders/{oid}", json={"qty": 10, "limit_price": "1000", "validity": "GTC",
                                             "kind": "LIMIT"})
    assert r.status_code == 200, r.text
    assert client.get(f"/orders/{oid}").json()["status"] == "PENDING"
    assert _reserved(client) == D("10000")


def test_trigger_to_limit_refused_when_cash_short_and_unchanged(client):
    tid = _trade(client)
    oid = client.post("/orders/trigger", json={"trade_id": tid, "qty": 600, "limit_price": "1000",
                                               "trigger_price": "990", "validity": "GTC"}).json()["order_id"]
    r = client.patch(f"/orders/{oid}", json={"qty": 600, "limit_price": "1000", "validity": "GTC",
                                             "kind": "LIMIT"})  # 600000 > 500000
    assert r.status_code == 422 and "insufficient" in r.json()["detail"]
    o = client.get(f"/orders/{oid}").json()
    assert o["status"] == "WAITING_TRIGGER" and o["qty"] == 600


def test_trigger_price_edit_keeps_waiting(client):
    tid = _trade(client)
    oid = client.post("/orders/trigger", json={"trade_id": tid, "qty": 10, "limit_price": "1000",
                                               "trigger_price": "990", "validity": "GTC"}).json()["order_id"]
    r = client.patch(f"/orders/{oid}", json={"qty": 10, "limit_price": "1010", "validity": "GTC",
                                             "kind": "TRIGGER", "trigger_price": "1005"})
    assert r.status_code == 200, r.text
    o = client.get(f"/orders/{oid}").json()
    assert o["status"] == "WAITING_TRIGGER" and o["trigger_price"] == "1005"


def test_omitted_kind_keeps_trigger(client):
    tid = _trade(client)
    oid = client.post("/orders/trigger", json={"trade_id": tid, "qty": 10, "limit_price": "1000",
                                               "trigger_price": "990", "validity": "GTC"}).json()["order_id"]
    r = client.patch(f"/orders/{oid}", json={"qty": 12, "limit_price": "1000", "validity": "GTC"})
    assert r.status_code == 200, r.text
    o = client.get(f"/orders/{oid}").json()
    assert o["status"] == "WAITING_TRIGGER" and o["trigger_price"] == "990" and o["qty"] == 12


def test_trigger_rule_limit_below_trigger_refused(client):
    tid = _trade(client)
    oid = _limit_buy(client, tid, qty=10, limit="1000")
    r = client.patch(f"/orders/{oid}", json={"qty": 10, "limit_price": "980", "validity": "GTC",
                                             "kind": "TRIGGER", "trigger_price": "990"})
    assert r.status_code == 422 and "at or above" in r.json()["detail"]
    assert client.get(f"/orders/{oid}").json()["status"] == "PENDING"


def test_filled_buy_cannot_be_edited(client):
    tid = _trade(client)
    oid = _limit_buy(client, tid, qty=5)
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    r = client.patch(f"/orders/{oid}", json={"qty": 5, "limit_price": "1400", "validity": "GTC",
                                             "kind": "TRIGGER", "trigger_price": "1390"})
    assert r.status_code == 409


def test_buy_edit_is_audited_with_status_change(client):
    tid = _trade(client)
    oid = _limit_buy(client, tid, qty=10, limit="1000")
    client.patch(f"/orders/{oid}", json={"qty": 10, "limit_price": "1000", "validity": "GTC",
                                         "kind": "TRIGGER", "trigger_price": "990"})
    c = api._conn()
    try:
        rows = c.execute("SELECT detail FROM audit_log WHERE event='ORDER_EDITED' AND entity_id=?",
                         (oid,)).fetchall()
    finally:
        c.close()
    assert len(rows) == 1 and "status PENDING->WAITING_TRIGGER" in rows[0][0]
