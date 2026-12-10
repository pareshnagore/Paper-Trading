"""Trailing stop (TRAILING_GAP): gap storage, high-water mark, edits, arming, migration.

Rules agreed 9 Dec 2026:
- The owner gives a gap in rupees per share, not a trigger. Trigger = high-water mark - gap.
- The high only ever rises, is stored on the order, and survives a restart and the session close
  (a GTC trailing stop resumes the next day at yesterday's high minus the gap).
- It fires on the same rule as an instant stop (LTP at or below the trigger) and becomes a normal
  market sell against the bid book.
- The "first stop below average cost" rule does not apply: the trigger is derived from the live
  price, so it can sit above cost and lock a gain.
- A trailing stop set before the entry fills is anchored to the arming fill's price.
"""

import time
from decimal import Decimal as D

import pytest

from app import api
from app.engine import stops as sp
from app.engine.matching import OrderType, Side
from app.store import ledger
from app.store import sell_legs as sl
from app.store import store as st
from tests.conftest import KEY, _depth_body
from tests.test_matching import RELIANCE_1442
from tests.test_sell_legs import _book, _fill_buy, _status, _trade


def _limit_buy(conn, tid, qty, price="1400"):
    return st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, qty, D(price))


# ---------- placement ----------

def test_trailing_stop_starts_at_the_price_minus_the_gap(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    res = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (res["order_id"],)).fetchone()
    assert row["sl_kind"] == "TRAILING_GAP"
    assert D(row["trigger_price"]) == D("1440")
    assert D(row["trail_gap"]) == D("10")
    assert D(row["hwm_price"]) == D("1450")
    assert res["trigger_price"] == "1440" and res["high"] == "1450"


def test_trailing_stop_reserves_its_shares(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))
    assert ledger.reserved_qty(conn, tid) == 10
    with pytest.raises(ledger.LedgerError, match="free position 0"):
        ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 1, D("1500"))


def test_trailing_needs_a_positive_gap(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    for gap in (None, D("0"), D("-1")):
        with pytest.raises(sp.StopError, match="positive gap"):
            sl.set_stop(conn, tid, sp.TRAILING, gap=gap, last_price=D("1450"))


def test_trailing_on_a_position_refused_without_a_live_price(conn):
    """Fail closed: the anchor is the live price, so there is nothing to derive a stop from."""
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    with pytest.raises(sp.StopError, match="no live price"):
        sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=None)


def test_trailing_gap_must_be_smaller_than_the_price(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    with pytest.raises(sp.StopError, match="smaller than the price"):
        sl.set_stop(conn, tid, sp.TRAILING, gap=D("1450"), last_price=D("1450"))


def test_trailing_may_sit_above_average_cost(conn):
    """The below-cost rule is for a fixed stop. A derived trigger above cost locks a gain."""
    tid = _trade(conn)
    _fill_buy(conn, tid, 10, price="1400")
    res = sl.set_stop(conn, tid, sp.TRAILING, gap=D("20"), last_price=D("1500"))
    assert D(res["trigger_price"]) == D("1480")  # above the 1400 average cost


# ---------- the trail ----------

def test_trail_rises_with_new_highs_and_never_falls(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    res = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))
    oid = res["order_id"]

    sl.activate_intraday(conn, KEY, D("1470"), 1)      # a new high
    row = conn.execute("SELECT trigger_price, hwm_price, status FROM orders WHERE id = ?",
                       (oid,)).fetchone()
    assert (D(row["trigger_price"]), D(row["hwm_price"])) == (D("1460"), D("1470"))
    assert row["status"] == "WAITING_TRIGGER"

    sl.activate_intraday(conn, KEY, D("1465"), 2)      # lower, above the stop: no change
    row = conn.execute("SELECT trigger_price, hwm_price, status FROM orders WHERE id = ?",
                       (oid,)).fetchone()
    assert (D(row["trigger_price"]), D(row["hwm_price"])) == (D("1460"), D("1470"))
    assert row["status"] == "WAITING_TRIGGER"


def test_trail_fires_at_the_stop_and_becomes_a_market_sell(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(conn, KEY, D("1470"), 1)      # stop 1460
    fired = sl.activate_intraday(conn, KEY, D("1460"), 2)
    assert fired == [oid]
    row = _status(conn, oid)
    assert row["status"] == "PENDING" and row["reason"] == "SL_TRIGGERED"
    detail = conn.execute("SELECT detail FROM audit_log WHERE event = 'SL_TRIGGERED' "
                          "AND entity_id = ?", (oid,)).fetchone()[0]
    assert "gap=10" in detail and "high=1470" in detail


def test_a_fired_trailing_stop_fills_against_the_book(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(conn, KEY, D("1439"), 1)      # below the 1440 stop: fires
    assert _status(conn, oid)["status"] == "PENDING"
    st.apply_snapshot(conn, oid, _book("1435", 10))
    assert _status(conn, oid)["status"] == "FILLED"
    assert ledger.position(conn, tid)[0] == 0


def test_the_high_survives_a_restart(tmp_path):
    """A restart (or the session close) does not reset the trail: GTC keeps yesterday's high."""
    db = tmp_path / "paper.db"
    c = st.connect(db)
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    tid = _trade(c)
    _fill_buy(c, tid, 10)
    oid = sl.set_stop(c, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(c, KEY, D("1470"), 1)         # high 1470, stop 1460
    c.close()

    st.reset_schema_cache()
    c = st.connect(db)                                  # a new process
    try:
        assert sl.activate_intraday(c, KEY, D("1465"), 2) == []   # no new high, no fire
        row = c.execute("SELECT trigger_price, hwm_price FROM orders WHERE id = ?", (oid,)).fetchone()
        assert (D(row["trigger_price"]), D(row["hwm_price"])) == (D("1460"), D("1470"))
        assert sl.activate_intraday(c, KEY, D("1459"), 3) == [oid]  # the stop still stands
    finally:
        c.close()


def test_a_closed_position_does_not_drag_its_stop_upwards(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    # Sell the shares by hand (a user sell, not the stop): the trade now holds nothing.
    o = st.place_order(conn, tid, Side.SELL, OrderType.LIMIT, 10, D("1500"))
    with st._tx(conn):
        conn.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                     " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)", (o, tid, "SELL", "1500", 10, "s1", 0, 1, 1, 1))
        conn.execute("UPDATE orders SET status='FILLED', filled_qty=10 WHERE id=?", (o,))
        st.sync_trade(conn, tid)
    assert ledger.position(conn, tid)[0] == 0
    before = tuple(conn.execute("SELECT trigger_price, hwm_price FROM orders WHERE id = ?",
                                (oid,)).fetchone())
    assert sl.activate_intraday(conn, KEY, D("1600"), 2) == []
    after = tuple(conn.execute("SELECT trigger_price, hwm_price FROM orders WHERE id = ?",
                               (oid,)).fetchone())
    assert after == before


# ---------- editing ----------

def test_edit_gap_moves_the_same_stop_from_the_stored_high(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(conn, KEY, D("1470"), 1)          # high 1470, stop 1460
    res = sl.edit_sell(conn, oid, 10, kind="SL", sl_kind=sp.TRAILING, gap=D("20"),
                       last_price=D("1470"))
    assert D(res["trigger_price"]) == D("1450") and D(res["high"]) == D("1470")
    row = conn.execute("SELECT trigger_price, hwm_price, trail_gap FROM orders WHERE id = ?",
                       (oid,)).fetchone()
    assert (D(row["trigger_price"]), D(row["trail_gap"])) == (D("1450"), D("20"))


def test_edit_gap_that_would_fire_at_once_is_refused(conn):
    """A smaller gap raises the stop; above the last price it would exit on the next tick."""
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(conn, KEY, D("1470"), 1)          # high 1470
    with pytest.raises(sp.StopError, match="at or above the last price"):
        sl.edit_sell(conn, oid, 10, kind="SL", sl_kind=sp.TRAILING, gap=D("1"),
                     last_price=D("1465"))


def test_quantity_only_edit_keeps_the_gap(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.activate_intraday(conn, KEY, D("1470"), 1)
    res = sl.edit_sell(conn, oid, 4, kind="SL", sl_kind=sp.TRAILING, last_price=D("1465"))
    assert res["qty"] == 4 and D(res["trail_gap"]) == D("10")
    assert D(res["trigger_price"]) == D("1460")


def test_switching_a_trailing_stop_to_instant_clears_the_gap(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))["order_id"]
    sl.edit_sell(conn, oid, 10, kind="SL", sl_kind=sp.INTRADAY, trigger=D("1410"),
                 last_price=D("1450"))
    row = conn.execute("SELECT sl_kind, trigger_price, trail_gap, hwm_price FROM orders "
                       "WHERE id = ?", (oid,)).fetchone()
    assert row["sl_kind"] == "INTRADAY_HARD" and D(row["trigger_price"]) == D("1410")
    assert row["trail_gap"] is None and row["hwm_price"] is None


def test_instant_to_trailing_anchors_at_the_live_price(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 10)
    oid = sl.set_stop(conn, tid, sp.INTRADAY, D("1350"), last_price=D("1450"))["order_id"]
    res = sl.edit_sell(conn, oid, 10, kind="SL", sl_kind=sp.TRAILING, gap=D("15"),
                       last_price=D("1450"))
    assert D(res["trigger_price"]) == D("1435") and D(res["high"]) == D("1450")


# ---------- before the entry fills ----------

def test_pending_trailing_stop_needs_no_price_and_arms_at_the_fill(conn):
    tid = _trade(conn)
    res = sl.set_stop(conn, tid, sp.TRAILING, gap=D("5"))
    assert res["state"] == "PENDING_ENTRY" and res["trigger_price"] is None
    p = conn.execute("SELECT sl_kind, trigger_price, trail_gap FROM pending_stops WHERE trade_id = ?",
                     (tid,)).fetchone()
    assert p["sl_kind"] == "TRAILING_GAP" and p["trigger_price"] is None and D(p["trail_gap"]) == D("5")

    buy = _limit_buy(conn, tid, 10, price="1400")
    st.apply_snapshot(conn, buy, _book("1399", 20))
    oid = sl.active_sl(conn, tid)["id"]
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (oid,)).fetchone()
    assert row["sl_kind"] == "TRAILING_GAP"
    # The buy fills at the ask, 1399.05: the stop is that price minus the gap.
    assert D(row["trigger_price"]) == D("1399.05") - D("5")
    assert D(row["hwm_price"]) == D("1399.05")


def test_pending_trailing_stop_cannot_open_above_the_market(conn):
    """Anchoring to the fill, not to the limit: a fill well below the limit cannot fire at once."""
    tid = _trade(conn)
    sl.set_stop(conn, tid, sp.TRAILING, gap=D("1"))
    buy = _limit_buy(conn, tid, 10, price="1400")
    st.apply_snapshot(conn, buy, _book("1300", 20))   # fills far below the 1400 limit
    oid = sl.active_sl(conn, tid)["id"]
    row = conn.execute("SELECT trigger_price, hwm_price FROM orders WHERE id = ?", (oid,)).fetchone()
    assert D(row["trigger_price"]) == D("1299.05") and D(row["hwm_price"]) == D("1300.05")


# ---------- migration ----------

LEGACY_ORDERS = """
CREATE TABLE orders (
    id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL REFERENCES trades(id),
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type TEXT NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
    qty INTEGER NOT NULL CHECK (qty > 0),
    limit_price TEXT,
    validity TEXT NOT NULL CHECK (validity IN ('GTC', 'DAY')),
    status TEXT NOT NULL CHECK (status IN
        ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED', 'FILLED',
         'CANCELLED', 'EXPIRED', 'REJECTED', 'REPLACED')),
    filled_qty INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
    reason TEXT,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    trigger_price TEXT,
    sl_kind TEXT CHECK (sl_kind IN ('INTRADAY_HARD', 'CANDLE15_CLOSE', 'DAILY_CLOSE')),
    parent_order_id TEXT,
    breached_on TEXT,
    triggered_at_ms INTEGER,
    eod_pending_date TEXT,
    qty_follows_fill INTEGER NOT NULL DEFAULT 0,
    CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL)),
    CHECK (trigger_price IS NULL OR (side = 'BUY' AND order_type = 'LIMIT' AND sl_kind IS NULL)
                                 OR (side = 'SELL' AND order_type = 'MARKET' AND sl_kind IS NOT NULL)),
    CHECK (sl_kind IS NULL OR (side = 'SELL' AND order_type = 'MARKET' AND trigger_price IS NOT NULL))
);
"""

LEGACY_PENDING = """
CREATE TABLE pending_stops (
    trade_id TEXT PRIMARY KEY REFERENCES trades(id),
    sl_kind TEXT NOT NULL CHECK (sl_kind IN ('INTRADAY_HARD', 'CANDLE15_CLOSE', 'DAILY_CLOSE')),
    trigger_price TEXT NOT NULL,
    planned_entry TEXT,
    created_at_ms INTEGER NOT NULL
);
"""


@pytest.fixture()
def legacy_db(tmp_path):
    """A database with the pre-trailing orders and pending_stops definitions.

    The tables are rebuilt into their old shape the safe way (create __new, copy, drop, rename):
    renaming the live table would rewrite the child foreign keys in executions and
    processed_snapshots, which is the trap this migration itself has to avoid.
    """
    import sqlite3
    db = tmp_path / "paper.db"
    st.reset_schema_cache()
    c = st.connect(db)
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    tid = _trade(c)
    _fill_buy(c, tid, 10)
    oid = sl.set_stop(c, tid, sp.INTRADAY, D("1300"), last_price=D("1450"))["order_id"]
    other = st.create_trade(
        c, c.execute("SELECT id FROM portfolios WHERE name='Momentum'").fetchone()[0], KEY)
    c.close()

    c = sqlite3.connect(str(db), isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = OFF")
    for table, legacy in (("orders", LEGACY_ORDERS), ("pending_stops", LEGACY_PENDING)):
        old = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        c.execute(legacy.replace(f"CREATE TABLE {table} (", f"CREATE TABLE {table}__new ("))
        keep = [col for col in old
                if col in {r[1] for r in c.execute(f"PRAGMA table_info({table}__new)")}]
        cols = ", ".join(keep)
        c.execute(f"INSERT INTO {table}__new ({cols}) SELECT {cols} FROM {table}")
        c.execute(f"DROP TABLE {table}")
        c.execute(f"ALTER TABLE {table}__new RENAME TO {table}")
    c.execute("CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders(trade_id)")
    c.close()
    st.reset_schema_cache()
    yield db, tid, oid, other


def test_migration_widens_both_tables_and_keeps_every_row(legacy_db):
    db, tid, oid, other = legacy_db
    c = st.connect(db)                       # runs the migration
    try:
        for table in ("orders", "pending_stops"):
            sql = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name = ?",
                            (table,)).fetchone()[0]
            assert "TRAILING_GAP" in sql
        assert "trail_gap" in {r[1] for r in c.execute("PRAGMA table_info(orders)")}
        assert "hwm_price" in {r[1] for r in c.execute("PRAGMA table_info(orders)")}
        assert "trail_gap" in {r[1] for r in c.execute("PRAGMA table_info(pending_stops)")}
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        row = c.execute("SELECT sl_kind, trigger_price FROM orders WHERE id = ?", (oid,)).fetchone()
        assert row["sl_kind"] == "INTRADAY_HARD" and D(row["trigger_price"]) == D("1300")

        # The widened table accepts a trailing stop...
        res = sl.set_stop(c, tid, sp.TRAILING, gap=D("10"), last_price=D("1450"))
        assert res["state"] == "ORDER"
        # ...and a write through the child-table path still lands (the rebuild kept the keys).
        buy = _limit_buy(c, other, 1, price="1400")
        st.apply_snapshot(c, buy, _book("1399", 5))
        assert ledger.position(c, other)[0] == 1
    finally:
        c.close()


def test_migration_is_idempotent(legacy_db):
    db, _, _, _ = legacy_db
    c = st.connect(db)
    c.close()
    st.reset_schema_cache()
    c = st.connect(db)                       # a second process: nothing left to do
    try:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT count(*) FROM orders").fetchone()[0] >= 1
    finally:
        c.close()


# ---------- the risk readout must survive a stop that has no price yet ----------

def test_trade_risk_with_a_pending_trailing_stop_has_no_planned_risk(conn):
    """A trailing stop requested before the fill has no trigger: the readout must not do arithmetic."""
    from app.engine import risk
    tid = _trade(conn)
    sl.set_stop(conn, tid, sp.TRAILING, gap=D("5"))
    r = risk.trade_risk(conn, tid)
    assert r.stop is None and r.planned_risk is None


def test_trade_risk_still_reads_a_pending_instant_stop(conn):
    from app.engine import risk
    tid = _trade(conn)
    sl.set_stop(conn, tid, sp.INTRADAY, D("1300"), planned_entry=D("1400"))
    assert risk.trade_risk(conn, tid).stop == D("1300")


def test_portfolio_readout_and_summary_survive_a_pending_trailing_stop(client):
    """The 500 of 10 Dec: a pending trailing stop crashed both portfolio endpoints.

    The crash was in the readout's per-trade loop, before the position check, so a trade whose buy
    had not filled yet was enough to take the whole portfolio down.
    """
    tid = _api_trade(client)
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 5, "limit_price": "1400", "validity": "GTC",
                                     "stop": {"kind": "TRAILING_GAP", "trail_gap": "8"}})
    assert r.status_code == 200, r.text
    portfolio = client.get("/portfolios").json()[0]["id"]
    readout = client.get(f"/portfolios/{portfolio}/readout")
    assert readout.status_code == 200, readout.text
    body = readout.json()
    # Nothing filled yet, so no position is listed and nothing claims a stop price.
    assert body["positions"] == []
    assert body["equity"] == body["cash"]
    summary = client.get(f"/portfolios/{portfolio}/summary")
    assert summary.status_code == 200, summary.text


# ---------- API ----------

def _mark(price):
    """A fresh live mark, the way the feed runner publishes one."""
    if api._State.marks is None:
        from app.feed.marks import MarkBook
        api._State.marks = MarkBook()
    api._State.marks.update(KEY, D(price), int(time.time() * 1000))


def _open(client, tid, qty=10, price="1400"):
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": qty, "limit_price": price, "validity": "GTC"})
    assert r.status_code == 200, r.text
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))


def _api_trade(client):
    return client.post("/trades", json={"portfolio": "Momentum", "instrument_key": KEY,
                                        "symbol": "RELIANCE"}).json()["trade_id"]


def test_api_sets_a_trailing_stop(client):
    tid = _api_trade(client)
    _open(client, tid, qty=10)
    _mark("1450")
    r = client.post(f"/trades/{tid}/stops", json={"kind": "TRAILING_GAP", "trail_gap": "10"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sl_kind"] == "TRAILING_GAP" and D(body["trigger_price"]) == D("1440")
    assert body["high"] == "1450" and D(body["trail_gap"]) == D("10")


def test_api_refuses_a_trailing_stop_with_no_live_price(client):
    tid = _api_trade(client)
    _open(client, tid, qty=10)
    api._State.marks = None                      # no live book at all: fail closed
    r = client.post(f"/trades/{tid}/stops", json={"kind": "TRAILING_GAP", "trail_gap": "10"})
    assert r.status_code == 422 and "no live price" in r.json()["detail"]


def test_api_edit_moves_the_gap(client):
    tid = _api_trade(client)
    _open(client, tid, qty=10)
    _mark("1450")
    oid = client.post(f"/trades/{tid}/stops",
                      json={"kind": "TRAILING_GAP", "trail_gap": "10"}).json()["order_id"]
    r = client.patch(f"/orders/{oid}", json={"qty": 10, "kind": "SL", "sl_kind": "TRAILING_GAP",
                                             "trail_gap": "25"})
    assert r.status_code == 200, r.text
    assert D(r.json()["trigger_price"]) == D("1425")


def test_api_orders_list_carries_the_gap_and_the_high(client):
    tid = _api_trade(client)
    _open(client, tid, qty=10)
    _mark("1450")
    oid = client.post(f"/trades/{tid}/stops",
                      json={"kind": "TRAILING_GAP", "trail_gap": "10"}).json()["order_id"]
    rows = client.get(f"/orders?trade_id={tid}").json()
    row = next(o for o in rows if o["id"] == oid)
    assert D(row["trail_gap"]) == D("10") and D(row["hwm_price"]) == D("1450")


def test_api_buy_with_a_trailing_bracket_arms_after_the_fill(client):
    tid = _api_trade(client)
    r = client.post("/orders", json={"trade_id": tid, "side": "BUY", "order_type": "LIMIT",
                                     "qty": 5, "limit_price": "1400", "validity": "GTC",
                                     "stop": {"kind": "TRAILING_GAP", "trail_gap": "8"}})
    assert r.status_code == 200, r.text
    assert r.json()["protection"]["state"] == "PENDING_ENTRY"
    client.post(f"/snapshots/{KEY}", json=_depth_body(RELIANCE_1442))
    stops = client.get(f"/orders?trade_id={tid}").json()
    armed = [o for o in stops if o["sl_kind"] == "TRAILING_GAP" and o["status"] == "WAITING_TRIGGER"]
    assert len(armed) == 1
    # Anchored to the fill (1367.8), not to the 1400 limit.
    assert D(armed[0]["trigger_price"]) == D("1367.8") - D("8")
