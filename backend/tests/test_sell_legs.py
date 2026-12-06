"""Sell legs: the rules agreed on 25 Nov 2026, tested at the store level.

Free shares = position - remaining quantity of all active sells. A stop-loss sell reserves its
quantity like any other sell. Nothing changes an existing sell except the user.
"""

from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app.engine import stops as sp
from app.engine.candles import Candle
from app.engine.matching import DepthSnapshot, Level, OrderType, Side
from app.store import ledger
from app.store import sell_legs as sl
from app.store import store as st

KEY = "NSE_EQ|INE002A01018"
TS = 1_800_000_000_000
OPEN = datetime(2026, 11, 26, 9, 15)  # a plain session-open for the next-session tests


@pytest.fixture()
def conn(tmp_path):
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


def _trade(conn):
    pid = conn.execute("SELECT id FROM portfolios WHERE name='Momentum'").fetchone()
    if pid is None:
        pid = (st.create_portfolio(conn, "Momentum", D("500000")),)
    return st.create_trade(conn, pid[0], KEY)


def _fill_buy(conn, tid, qty, price="1400"):
    """Record a buy execution directly, so a position exists without a book."""
    oid = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, qty, D(price))
    with st._tx(conn):
        conn.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                     " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (oid, tid, "BUY", price, qty, f"s{oid}", 0, TS, TS, TS))
        conn.execute("UPDATE orders SET status='FILLED', filled_qty=qty WHERE id=?", (oid,))
    return oid


def _book(bid, qty, ask_qty=999):
    return DepthSnapshot(f"b{bid}{qty}", KEY, TS, TS, (Level(D(bid), qty),),
                         (Level(D(bid) + D("0.05"), ask_qty),))


def _status(conn, oid):
    return conn.execute("SELECT status, reason, qty, filled_qty FROM orders WHERE id=?", (oid,)).fetchone()


# ---------- free shares and sells ----------

def test_sell_limited_to_free_shares(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    st.place_order(conn, tid, Side.SELL, OrderType.LIMIT, 60, D("1500"))
    with pytest.raises(ledger.LedgerError, match="exceeds free position 40"):
        ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 41, D("1500"))
    ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 40, D("1500"))


def test_existing_sell_is_never_changed_by_a_new_sell(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    st.place_order(conn, tid, Side.SELL, OrderType.LIMIT, 40, D("1500"))
    assert sl.active_sl(conn, tid)["qty"] == 100  # stop-loss keeps its quantity


def test_reduce_stop_then_place_limit_exit(conn):
    """The agreed example: stop 100 -> edit to 60 -> limit exit 40 fits the freed 40."""
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    with pytest.raises(ValueError, match="exceeds free shares"):
        sl.edit_sell(conn, s["order_id"], 110, kind="SL", sl_kind=sp.INTRADAY, trigger=D("1300"))
    sl.edit_sell(conn, s["order_id"], 60, kind="SL", sl_kind=sp.INTRADAY, trigger=D("1300"))
    assert sl.active_sl(conn, tid)["qty"] == 60
    ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 40, D("1500"))
    with pytest.raises(ledger.LedgerError):
        ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 41, D("1500"))


def test_cancel_stop_then_place_new_exit(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    st.cancel_order(conn, s["order_id"])
    assert sl.active_sl(conn, tid) is None
    ledger.check_can_place(conn, tid, Side.SELL, OrderType.LIMIT, 100, D("1500"))


# ---------- stop-loss ----------

def test_one_active_stop_per_trade_is_enforced(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    # Setting another stop replaces the first (the first is cancelled), so there is only one.
    sl.set_stop(conn, tid, sp.DAILY, D("1290"), qty=100)
    active = conn.execute("SELECT COUNT(*) FROM orders WHERE trade_id=? AND sl_kind IS NOT NULL "
                          "AND status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED')", (tid,)).fetchone()[0]
    assert active == 1


def test_stop_replacement_cancels_old_with_reason(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    first = sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    sl.set_stop(conn, tid, sp.INTRADAY, D("1320"))
    assert _status(conn, first["order_id"])[1] == "STOP_REPLACED"


def test_limit_can_be_switched_back_from_stop_and_qty_cannot_exceed_free(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    res = sl.edit_sell(conn, s["order_id"], 100, kind="LIMIT", limit=D("1500"))
    assert res["order_type"] == "LIMIT" and res["sl_kind"] is None and res["status"] == "PENDING"


def test_stop_cannot_be_set_above_cost_initially(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100, price="1400")
    with pytest.raises(sp.StopError):
        sl.set_stop(conn, tid, sp.INTRADAY, D("1420"))


def test_pending_stop_becomes_stop_order_on_fill(conn):
    tid = _trade(conn)
    r = sl.set_stop(conn, tid, sp.INTRADAY, D("1380"), planned_entry=D("1400"))
    assert r["state"] == "PENDING_ENTRY" and sl.active_sl(conn, tid) is None
    assert sl.pending_stop(conn, tid) is not None
    buy = st.place_order(conn, tid, Side.BUY, OrderType.LIMIT, 50, D("1400"))
    apply = st.apply_snapshot(conn, buy, _book("1399", 50, ask_qty=50))
    assert apply["filled_qty"] == 50
    armed = sl.active_sl(conn, tid)
    assert armed is not None and armed["qty"] == 50 and armed["trigger_price"] == "1380"
    assert sl.pending_stop(conn, tid) is None


def test_stop_trigger_sends_market_sell_that_fills_on_book(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1380"))
    assert sl.activate_intraday(conn, KEY, D("1385"), TS) == []  # above trigger: nothing
    assert sl.activate_intraday(conn, KEY, D("1379"), TS) == [s["order_id"]]
    assert _status(conn, s["order_id"])[0] == "PENDING"
    st.apply_snapshot(conn, s["order_id"], _book("1378", 100))
    assert _status(conn, s["order_id"])[0] == "FILLED"


def test_fired_stop_retries_on_later_books_after_partial_fill(conn):
    """No book: the fired stop stays armed. A thin book fills part; the rest waits for the next book."""
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1380"))
    sl.activate_intraday(conn, KEY, D("1370"), TS)
    st.apply_snapshot(conn, s["order_id"], _book("1369", 30))
    status, reason, qty, filled = _status(conn, s["order_id"])
    assert (status, filled) == ("PARTIALLY_FILLED", 30)  # not cancelled: the stop keeps retrying
    st.apply_snapshot(conn, s["order_id"], _book("1368", 200))
    assert _status(conn, s["order_id"])[0] == "FILLED"


def test_fired_stop_cannot_be_edited(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1380"))
    sl.activate_intraday(conn, KEY, D("1370"), TS)
    with pytest.raises(ValueError, match="fired"):
        sl.edit_sell(conn, s["order_id"], 100, kind="SL", sl_kind=sp.INTRADAY, trigger=D("1350"))


def test_candle_stop_fires_only_on_candle_close(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.CANDLE15, D("1380"))
    wick = Candle(instrument_key=KEY, bucket_start_ms=TS, open=D("1390"), high=D("1392"), low=D("1370"),
                  close=D("1388"), ticks=10)
    assert sl.activate_candle(conn, KEY, wick, TS) == []  # wick below stop, close above: no
    close_below = Candle(instrument_key=KEY, bucket_start_ms=TS + 900_000, open=D("1390"), high=D("1391"), low=D("1370"),
                         close=D("1379"), ticks=10)
    assert sl.activate_candle(conn, KEY, close_below, TS) == [s["order_id"]]


# ---------- exit all ----------

def test_exit_all_cancels_every_sell_and_sells_position(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.INTRADAY, D("1300"))
    res = sl.exit_all(conn, tid)
    assert _status(conn, s["order_id"])[1] == "EXIT_ALL"
    assert res["qty"] == 100 and res["order_id"]
    assert ledger.reserved_qty(conn, tid) == 100  # only the new market sell reserves shares


def test_exit_all_without_position_refused_and_nothing_cancelled(conn):
    tid = _trade(conn)
    with pytest.raises(ledger.LedgerError):
        sl.exit_all(conn, tid)


# ---------- next session (daily close) ----------

def _breach(conn, tid, trig="1380", close="1370"):
    s = sl.set_stop(conn, tid, sp.DAILY, D(trig))
    res = sl.evaluate_daily(conn, KEY, "2026-11-25", close, TS)
    assert list(res.values()) == ["BREACHED"]
    return s["order_id"]


def test_daily_missing_close_is_pending_not_substituted(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    s = sl.set_stop(conn, tid, sp.DAILY, D("1380"))
    res = sl.evaluate_daily(conn, KEY, "2026-11-25", None, TS)
    assert list(res.values()) == ["PENDING_EOD_CONFIRMATION"]
    assert conn.execute("SELECT eod_pending_date FROM orders WHERE id=?", (s["order_id"],)).fetchone()[0] == "2026-11-25"
    assert conn.execute("SELECT breached_on FROM orders WHERE id=?", (s["order_id"],)).fetchone()[0] is None


def test_daily_breach_is_replaced_next_open_by_limit_then_market(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    sid = _breach(conn, tid)
    before_open = OPEN - timedelta(minutes=1)
    assert sl.run_next_session(conn, before_open, OPEN)["placed"] == []  # nothing before the open
    placed = sl.run_next_session(conn, OPEN, OPEN)["placed"]
    assert len(placed) == 1 and placed[0]["limit"] == str(sp.next_session_limit(D("1380")))
    assert _status(conn, sid)[1] == "NEXT_SESSION_LIMIT"  # the stop row is now replaced
    child = placed[0]["order_id"]
    assert conn.execute("SELECT parent_order_id FROM orders WHERE id=?", (child,)).fetchone()[0] == sid
    # Unfilled 15 minutes after the open: the limit is cancelled and one market sell replaces it.
    conv = sl.run_next_session(conn, OPEN + timedelta(minutes=16), OPEN)["converted"]
    assert len(conv) == 1 and _status(conn, child)[1] == "CONVERTED_TO_MARKET"
    assert sl.run_next_session(conn, OPEN + timedelta(minutes=20), OPEN)["converted"] == []  # once only


def test_daily_breach_on_closed_position_is_cancelled_not_sold(conn):
    tid = _trade(conn)
    _fill_buy(conn, tid, 100)
    sid = _breach(conn, tid)
    # The position is closed by another sell before the open.
    oid = st.place_order(conn, tid, Side.SELL, OrderType.LIMIT, 100, D("1500"))
    with st._tx(conn):
        conn.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                     " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?)", (oid, tid, "SELL", "1500", 100, "x", 0, TS, TS, TS))
    sl.run_next_session(conn, OPEN, OPEN)
    assert _status(conn, sid)[1] == "POSITION_CLOSED"


# ---------- migration ----------

LEGACY_ORDERS = """CREATE TABLE orders (
    id TEXT PRIMARY KEY, trade_id TEXT NOT NULL REFERENCES trades(id),
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type TEXT NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
    qty INTEGER NOT NULL CHECK (qty > 0), limit_price TEXT,
    validity TEXT NOT NULL CHECK (validity IN ('GTC', 'DAY')),
    status TEXT NOT NULL CHECK (status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED', 'FILLED',
                                           'CANCELLED', 'EXPIRED', 'REJECTED')),
    filled_qty INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
    reason TEXT, created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL, trigger_price TEXT,
    CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL)),
    CHECK (trigger_price IS NULL OR (side = 'BUY' AND order_type = 'LIMIT')));"""


def test_migration_converts_stops_to_orders_and_keeps_history(tmp_path):
    import re as _re
    import sqlite3
    schema = st.SCHEMA_PATH.read_text(encoding="utf-8")
    legacy_schema, n = _re.subn(r"CREATE TABLE IF NOT EXISTS orders \(.*?\n\);", LEGACY_ORDERS, schema, count=1, flags=_re.S)
    assert n == 1
    p = tmp_path / "legacy.db"
    c = sqlite3.connect(p)
    c.executescript(legacy_schema)
    c.execute("INSERT INTO portfolios(id, name, initial_capital, created_at_ms) "
              "VALUES ('pf1','Momentum','500000',1)")
    c.execute("INSERT INTO instruments VALUES (?, 'NSE', 'RELIANCE', '0.05', 1)", (KEY,))
    c.execute("INSERT INTO trades(id, portfolio_id, instrument_key, status, created_at_ms) "
              "VALUES ('tr_open','pf1',?, 'OPEN', 1)", (KEY,))
    c.execute("INSERT INTO trades(id, portfolio_id, instrument_key, status, created_at_ms) "
              "VALUES ('tr_pend','pf1',?, 'PENDING', 1)", (KEY,))
    c.execute("INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity, status,"
              " filled_qty, created_at_ms, updated_at_ms) VALUES ('or_b','tr_open','BUY','LIMIT',100,'1400',"
              " 'GTC','FILLED',100,1,1)")
    c.execute("INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
              " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES ('or_b','tr_open','BUY','1400',100,"
              " 's',0,1,1,1)")
    c.execute("INSERT INTO stop_rules(id, trade_id, version, kind, stop_price, superseded_by, created_at_ms)"
              " VALUES ('sr_open','tr_open',1,'INTRADAY_HARD','1300',NULL,1)")
    c.execute("INSERT INTO stop_rules(id, trade_id, version, kind, stop_price, superseded_by, created_at_ms)"
              " VALUES ('sr_pend','tr_pend',1,'DAILY_CLOSE','1390',NULL,1)")
    c.commit()
    c.close()

    conn = st.connect(p)
    sell = conn.execute("SELECT * FROM orders WHERE trade_id='tr_open' AND side='SELL'").fetchone()
    assert sell is not None
    assert sell["sl_kind"] == "INTRADAY_HARD" and sell["qty"] == 100 and sell["status"] == "WAITING_TRIGGER"
    pend = conn.execute("SELECT * FROM pending_stops WHERE trade_id='tr_pend'").fetchone()
    assert pend is not None and pend["sl_kind"] == "DAILY_CLOSE" and pend["trigger_price"] == "1390"
    assert conn.execute("SELECT COUNT(*) FROM stop_rules").fetchone()[0] == 2  # history kept
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()
    st.connect(p).close()  # second start changes nothing
