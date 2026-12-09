"""Sell legs: exits, stop-loss sells, edits, and the next-session path (paper-trading v1).

Rules (agreed 25 Nov 2026):
- Every sell is a real order with its own id.
- Free shares for a new sell = open position - remaining quantity of all active sell orders.
  A stop-loss sell reserves its quantity like any other sell.
- Nothing changes an existing sell except the user (edit or cancel). A new sell never
  shrinks or cancels an old one.
- At most one active stop-loss sell per trade (index uq_one_active_sl).
- A stop set before the entry fills is a pending_stops row, not an order. When the position
  opens it becomes a stop-loss sell, sized to the free shares then.
- Triggers:
    INTRADAY_HARD   LTP at or below the trigger
    CANDLE15_CLOSE  completed 15-minute candle close at or below the trigger
    DAILY_CLOSE     official close at or below the trigger. Recorded as breached_on; at the next
                    session open the stop-loss is replaced by a DAY limit at 1% below the trigger,
                    which becomes a market sell after 15 minutes unfilled.
- A fired stop becomes a market sell (PENDING). It stays active and retries on each usable
  book until it fills or is cancelled.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from app.engine import stops as sp
from app.engine.matching import OrderType, Side
from app.store import ledger
from app.store import store as st

ACTIVE_SELL = ("WAITING_TRIGGER", "PENDING", "PARTIALLY_FILLED")
CONVERT_AFTER = timedelta(minutes=15)
NEXT_SESSION_LIMIT = "NEXT_SESSION_LIMIT"
NEXT_SESSION_MARKET = "NEXT_SESSION_MARKET"


# ---------- reads ----------

def active_sl(conn, trade_id: str):
    return conn.execute(
        "SELECT * FROM orders WHERE trade_id = ? AND sl_kind IS NOT NULL "
        "AND status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED')", (trade_id,)).fetchone()


def pending_stop(conn, trade_id: str):
    return conn.execute("SELECT * FROM pending_stops WHERE trade_id = ?", (trade_id,)).fetchone()


def protected_trades(conn) -> set[str]:
    """Trade ids that have protection, for screens that only ask whether a trade has any.

    Same rule as current_stop(), answered for every trade at once.
    """
    marks = ",".join("?" * len(ACTIVE_SELL))
    rows = conn.execute(
        f"SELECT DISTINCT trade_id FROM orders WHERE sl_kind IS NOT NULL "
        f"AND status IN ({marks}) UNION SELECT trade_id FROM pending_stops", ACTIVE_SELL)
    return {r[0] for r in rows}


def current_stop(conn, trade_id: str) -> dict | None:
    """The trade's protection as the app shows it: the active stop-loss sell, or the pending stop."""
    sl = active_sl(conn, trade_id)
    if sl is not None:
        return {"state": "ORDER", "order_id": sl["id"], "sl_kind": sl["sl_kind"],
                "trigger_price": sl["trigger_price"], "qty": sl["qty"], "status": sl["status"],
                "fired": sl["triggered_at_ms"] is not None, "breached_on": sl["breached_on"],
                "trail_gap": sl["trail_gap"], "high": sl["hwm_price"]}
    p = pending_stop(conn, trade_id)
    if p is not None:
        return {"state": "PENDING_ENTRY", "order_id": None, "sl_kind": p["sl_kind"],
                "trigger_price": p["trigger_price"], "qty": None, "status": "PENDING_ENTRY",
                "fired": False, "breached_on": None, "trail_gap": p["trail_gap"], "high": None}
    return None


def _reference(conn, trade_id: str, planned_entry: Decimal | None) -> Decimal:
    qty, avg = ledger.position(conn, trade_id)
    if qty > 0:
        return avg
    if planned_entry is not None:
        return planned_entry
    raise sp.StopError("no open position and no planned entry: cannot validate the stop")


def _insert(conn, trade_id: str, side: str, otype: str, qty: int, limit: Decimal | None,
            validity: str, status: str, *, sl_kind: str | None = None,
            trigger: Decimal | None = None, parent: str | None = None,
            reason: str | None = None, qty_follows_fill: bool = False,
            trail_gap: Decimal | None = None, high: Decimal | None = None) -> str:
    """Raw insert. The caller owns the transaction."""
    oid = f"or_{uuid.uuid4().hex[:8]}"
    ts = st.now_ms()
    conn.execute(
        "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity, status,"
        " filled_qty, reason, created_at_ms, updated_at_ms, trigger_price, sl_kind, parent_order_id,"
        " qty_follows_fill, trail_gap, hwm_price)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (oid, trade_id, side, otype, qty, None if limit is None else str(limit), validity, status,
         reason, ts, ts, None if trigger is None else str(trigger), sl_kind, parent,
         int(qty_follows_fill), None if trail_gap is None else str(trail_gap),
         None if high is None else str(high)))
    return oid


# ---------- stop placement ----------

def check_not_breached(kind: str, trigger: Decimal, last_price: Decimal | None,
                       open_qty: int) -> None:
    """Refuse a stop that is already breached on a position we hold.

    A stop at or above the last price fires on the very next tick: that is an instant market
    exit, not protection. Only the price-triggered rules are measured against the last price; the
    daily rule is measured against the official close instead (see the EOD scheduler).
    """
    if open_qty <= 0 or last_price is None:
        return
    if kind in (sp.INTRADAY, sp.CANDLE15, sp.TRAILING) and trigger >= last_price:
        raise sp.StopError(f"stop {trigger} is at or above the last price {last_price}: "
                           "it would fire at once")


def validate(conn, trade_id: str, kind: str, trigger: Decimal | None,
             planned_entry: Decimal | None = None,
             last_price: Decimal | None = None,
             gap: Decimal | None = None) -> Decimal | None:
    """Refuse a stop that the rules do not allow, and return the trigger to store.

    `last_price` is the live last traded price when the caller has one; without it the
    already-breached check cannot run (no book loaded yet).

    A trailing stop is different from the price-triggered kinds: the owner gives the gap and the
    trigger is derived from the live price (high-water mark minus gap). It is therefore not held
    to the "first stop below average cost" rule, which exists to stop a fixed stop being placed
    above the market — a derived trigger cannot be. With no live price, a trailing stop on a
    position is refused; asked for before the entry fills it returns None, and the arming fill's
    price anchors it (so a fill better than the limit can never place it above the market).
    """
    if kind not in sp.KINDS:
        raise sp.StopError(f"unsupported stop kind {kind}")
    open_q, _ = ledger.position(conn, trade_id)
    if kind == sp.TRAILING:
        if gap is None or gap <= 0:
            raise sp.StopError("a trailing stop needs a positive gap")
        if last_price is None:
            if open_q > 0:
                raise sp.StopError("no live price: a trailing stop needs a price to anchor to")
            return None
        derived = sp.trailing_trigger(last_price, gap)
        check_not_breached(kind, derived, last_price, open_q)
        return derived
    if trigger is None:
        raise sp.StopError("a stop needs a trigger price")
    ref = _reference(conn, trade_id, planned_entry)
    initial = active_sl(conn, trade_id) is None and pending_stop(conn, trade_id) is None
    sp.validate_stop(kind, trigger, ref, initial=initial)
    check_not_breached(kind, trigger, last_price, open_q)
    return trigger


def set_stop(conn, trade_id: str, kind: str, trigger: Decimal | None = None,
             planned_entry: Decimal | None = None, qty: int | None = None,
             last_price: Decimal | None = None, gap: Decimal | None = None) -> dict:
    """Protect a trade. Before the fill: a pending stop. After the fill: a stop-loss sell.

    Replacing an active stop-loss cancels it (reason STOP_REPLACED) and inserts the new one, so
    each version is its own order row. The new quantity defaults to the free shares.

    TRAILING_GAP takes a gap instead of a price: the stored trigger is the live price minus the
    gap and the high-water mark starts at that price. It then follows every new high (up only).
    """
    trigger = validate(conn, trade_id, kind, trigger, planned_entry, last_price, gap=gap)
    open_q, _ = ledger.position(conn, trade_id)
    old = active_sl(conn, trade_id)
    if old is not None and old["breached_on"] is not None:
        raise sp.StopError("stop already breached: a next-session exit is scheduled")
    if old is not None and old["status"] == "PENDING":
        raise sp.StopError("stop has fired and is selling: cancel it before setting another")
    ts = st.now_ms()
    if open_q == 0:
        with st._tx(conn):
            conn.execute("INSERT OR REPLACE INTO pending_stops(trade_id, sl_kind, trigger_price,"
                         " planned_entry, created_at_ms, trail_gap) VALUES (?, ?, ?, ?, ?, ?)",
                         (trade_id, kind, None if trigger is None else str(trigger),
                          None if planned_entry is None else str(planned_entry), ts,
                          None if gap is None else str(gap)))
            st._audit(conn, "STOP_PENDING", trade_id,
                      f"kind={kind} trigger={trigger} gap={gap}")
        return {"state": "PENDING_ENTRY", "order_id": None, "sl_kind": kind,
                "trigger_price": None if trigger is None else str(trigger),
                "trail_gap": None if gap is None else str(gap), "qty": None}

    free = open_q - ledger.reserved_qty(conn, trade_id,
                                        exclude_order=old["id"] if old is not None else None)
    auto = qty is None          # sized to the free shares: follows later fills of the entry
    qty = free if auto else qty
    if qty <= 0 or qty > free:
        raise sp.StopError(f"stop qty {qty} must be between 1 and the free shares {free}")
    with st._tx(conn):
        if old is not None:
            conn.execute("UPDATE orders SET status = 'CANCELLED', reason = 'STOP_REPLACED', "
                         "updated_at_ms = ? WHERE id = ?", (ts, old["id"]))
            st._audit(conn, "STOP_REPLACED", old["id"], f"by new stop, trigger {old['trigger_price']}")
        conn.execute("DELETE FROM pending_stops WHERE trade_id = ?", (trade_id,))
        oid = _insert(conn, trade_id, "SELL", "MARKET", qty, None, "GTC", "WAITING_TRIGGER",
                      sl_kind=kind, trigger=trigger, qty_follows_fill=auto, trail_gap=gap,
                      high=last_price if kind == sp.TRAILING else None)
        st._audit(conn, "STOP_SET", oid, f"trade={trade_id} kind={kind} trigger={trigger} "
                                         f"qty={qty} gap={gap}")
    return {"state": "ORDER", "order_id": oid, "sl_kind": kind,
            "trigger_price": None if trigger is None else str(trigger),
            "trail_gap": None if gap is None else str(gap),
            "high": None if kind != sp.TRAILING else str(last_price),
            "qty": qty, "status": "WAITING_TRIGGER"}


def convert_pending_stop(conn, trade_id: str, arm_price: Decimal | None = None) -> str | None:
    """Called inside apply_snapshot's transaction after a buy fill. Turns a pending stop into a
    stop-loss sell once the position is open. No-op when nothing is pending or nothing is free.

    A pending trailing stop is anchored to the fill that arms it: its trigger is that fill's price
    minus the gap, so it can never start above the market.
    """
    p = pending_stop(conn, trade_id)
    if p is None:
        return None
    open_q, _ = ledger.position(conn, trade_id)
    if open_q <= 0:
        return None
    free = open_q - ledger.reserved_qty(conn, trade_id)
    if free <= 0:
        return None
    if p["sl_kind"] == sp.TRAILING:
        if arm_price is None:
            return None     # no fill price to anchor to: stay pending until one arrives
        high = Decimal(str(arm_price))
        trigger = sp.trailing_trigger(high, Decimal(p["trail_gap"]))
    else:
        high, trigger = None, Decimal(p["trigger_price"])
    conn.execute("DELETE FROM pending_stops WHERE trade_id = ?", (trade_id,))
    oid = _insert(conn, trade_id, "SELL", "MARKET", free, None, "GTC", "WAITING_TRIGGER",
                  sl_kind=p["sl_kind"], trigger=trigger, qty_follows_fill=True,
                  trail_gap=None if p["trail_gap"] is None else Decimal(p["trail_gap"]), high=high)
    st._audit(conn, "STOP_ARMED", oid,
              f"from pending entry: kind={p['sl_kind']} trigger={trigger} qty={free} "
              f"gap={p['trail_gap']} arm_price={arm_price}")
    return oid


def grow_auto_stop(conn, trade_id: str) -> str | None:
    """Grow an auto-sized stop-loss to the shares now held, after a later buy fill.

    Only a stop whose quantity was sized automatically (from a pending stop, or set without a
    quantity) follows the fills. A quantity the user set or edited is left alone: a deliberate
    partial stop must not be resized behind his back. Called inside the fill transaction.
    """
    sl = conn.execute(
        "SELECT id, qty FROM orders WHERE trade_id = ? AND sl_kind IS NOT NULL "
        "AND qty_follows_fill = 1 AND status = 'WAITING_TRIGGER'", (trade_id,)).fetchone()
    if sl is None:
        return None
    open_q, _ = ledger.position(conn, trade_id)
    free = open_q - ledger.reserved_qty(conn, trade_id, exclude_order=sl["id"])
    if free <= sl["qty"]:
        return None
    conn.execute("UPDATE orders SET qty = ?, updated_at_ms = ? WHERE id = ?",
                 (free, st.now_ms(), sl["id"]))
    st._audit(conn, "STOP_RESIZED", sl["id"], f"qty {sl['qty']}->{free} on later buy fill")
    return sl["id"]


# ---------- triggers ----------

def _fire(conn, oid: str, detail: str, ts_ms: int) -> None:
    with st._tx(conn):
        conn.execute("UPDATE orders SET status = 'PENDING', triggered_at_ms = ?, updated_at_ms = ?,"
                     " reason = 'SL_TRIGGERED' WHERE id = ? AND status = 'WAITING_TRIGGER'",
                     (ts_ms, ts_ms, oid))
        st._audit(conn, "SL_TRIGGERED", oid, detail)


def _trail(conn, oid: str, ltp: Decimal, gap: Decimal, high: str | None,
           ts_ms: int) -> Decimal | None:
    """Raise a trailing stop to the new high minus the gap. Up only.

    Returns the new trigger, or None when the price did not make a new high (the stored trigger
    stands). The high-water mark is stored on the order, so it survives a restart and the session
    close: a GTC trailing stop resumes the next day at yesterday's high minus the gap.
    No audit row per move: a fast market would write thousands. The order row holds the live
    values, and the fired trigger records the final high and gap.
    """
    stored = Decimal(high) if high is not None else None
    if stored is not None and ltp <= stored:
        return None
    trigger = sp.trailing_trigger(ltp, gap)
    with st._tx(conn):
        conn.execute("UPDATE orders SET hwm_price = ?, trigger_price = ?, updated_at_ms = ?"
                     " WHERE id = ? AND status = 'WAITING_TRIGGER'",
                     (str(ltp), str(trigger), ts_ms, oid))
    return trigger


def activate_intraday(conn, instrument_key: str, ltp: Decimal, ts_ms: int) -> list[str]:
    """Fire the price-triggered stops on this instrument: instant, and the trailing gap.

    A trailing stop is raised first (on a new high it cannot be breached by the same tick), then
    tested against the same rule as an instant stop.
    """
    rows = conn.execute(
        "SELECT o.id, o.trade_id, o.trigger_price, o.sl_kind, o.trail_gap, o.hwm_price "
        "FROM orders o JOIN trades t ON t.id = o.trade_id "
        "WHERE t.instrument_key = ? AND o.sl_kind IN ('INTRADAY_HARD', 'TRAILING_GAP') "
        "AND o.status = 'WAITING_TRIGGER'", (instrument_key,)).fetchall()
    fired = []
    for row in rows:
        oid, tid, trig, kind = row["id"], row["trade_id"], row["trigger_price"], row["sl_kind"]
        if ledger.position(conn, tid)[0] <= 0:
            continue
        detail = f"ltp={ltp} trigger={trig}"
        if kind == sp.TRAILING:
            gap = row["trail_gap"]
            if gap is None:
                continue
            raised = _trail(conn, oid, ltp, Decimal(gap), row["hwm_price"], ts_ms)
            if raised is not None:
                trig = raised
            detail = (f"ltp={ltp} trigger={trig} gap={gap} high="
                      f"{row['hwm_price'] if raised is None else ltp}")
        if not sp.intraday_triggered(ltp, Decimal(trig)):
            continue
        _fire(conn, oid, detail, ts_ms)
        fired.append(oid)
    return fired


def activate_candle(conn, instrument_key: str, candle, ts_ms: int) -> list[str]:
    rows = conn.execute(
        "SELECT o.id, o.trade_id, o.trigger_price FROM orders o JOIN trades t ON t.id = o.trade_id "
        "WHERE t.instrument_key = ? AND o.sl_kind = 'CANDLE15_CLOSE' AND o.status = 'WAITING_TRIGGER'",
        (instrument_key,)).fetchall()
    fired = []
    for oid, tid, trig in rows:
        if not sp.candle_breached(Decimal(str(candle.close)), Decimal(trig)):
            continue
        if ledger.position(conn, tid)[0] <= 0:
            continue
        _fire(conn, oid, f"bucket={candle.bucket_start_ms} close={candle.close} trigger={trig}", ts_ms)
        fired.append(oid)
    return fired


def evaluate_daily(conn, instrument_key: str, trade_date: str, official_close: str | None,
                   ts_ms: int) -> dict[str, str]:
    """Daily close check. Official close only: a missing close is PENDING, never substituted."""
    out = {}
    rows = conn.execute(
        "SELECT o.id, o.trigger_price FROM orders o JOIN trades t ON t.id = o.trade_id "
        "WHERE t.instrument_key = ? AND o.sl_kind = 'DAILY_CLOSE' AND o.status = 'WAITING_TRIGGER' "
        "AND o.breached_on IS NULL", (instrument_key,)).fetchall()
    for oid, trig in rows:
        if official_close is None:
            with st._tx(conn):
                conn.execute("UPDATE orders SET eod_pending_date = ? WHERE id = ?", (trade_date, oid))
                st._audit(conn, "EOD_PENDING", oid, f"no official close for {trade_date}; no substitute")
            out[oid] = "PENDING_EOD_CONFIRMATION"
            continue
        close = Decimal(official_close)
        if not sp.daily_breached(close, Decimal(trig)):
            with st._tx(conn):
                conn.execute("UPDATE orders SET eod_pending_date = NULL WHERE id = ?", (oid,))
            out[oid] = "NOT_BREACHED"
            continue
        with st._tx(conn):
            conn.execute("UPDATE orders SET breached_on = ?, eod_pending_date = NULL, updated_at_ms = ?"
                         " WHERE id = ?", (trade_date, ts_ms, oid))
            st._audit(conn, "DAILY_BREACH", oid, f"trade_date={trade_date} close={close} trigger={trig}")
        out[oid] = "BREACHED"
    return out


# ---------- next session ----------

def run_next_session(conn, now: datetime, session_open: datetime) -> dict:
    """Place next-session exits for breached daily stops, and convert stale limits to market.

    Idempotent: a breached stop is replaced once (REPLACED), and a limit converts once.
    """
    if now < session_open:
        return {"placed": [], "converted": []}
    ts = int(now.timestamp() * 1000)
    placed, converted = [], []
    breached = conn.execute(
        "SELECT * FROM orders WHERE sl_kind = 'DAILY_CLOSE' AND status = 'WAITING_TRIGGER' "
        "AND breached_on IS NOT NULL").fetchall()
    for sl in breached:
        tid = sl["trade_id"]
        open_q, _ = ledger.position(conn, tid)
        if open_q <= 0:
            with st._tx(conn):
                conn.execute("UPDATE orders SET status = 'CANCELLED', reason = 'POSITION_CLOSED', "
                             "updated_at_ms = ? WHERE id = ?", (ts, sl["id"]))
            continue
        free = open_q - ledger.reserved_qty(conn, tid, exclude_order=sl["id"])
        qty = min(sl["qty"], free)
        if qty <= 0:
            with st._tx(conn):
                conn.execute("UPDATE orders SET status = 'CANCELLED', reason = 'NO_FREE_SHARES', "
                             "updated_at_ms = ? WHERE id = ?", (ts, sl["id"]))
            continue
        limit = sp.next_session_limit(Decimal(sl["trigger_price"]))
        with st._tx(conn):
            conn.execute("UPDATE orders SET status = 'REPLACED', reason = ?, updated_at_ms = ?"
                         " WHERE id = ?", (NEXT_SESSION_LIMIT, ts, sl["id"]))
            child = _insert(conn, tid, "SELL", "LIMIT", qty, limit, "DAY", "PENDING",
                            reason=NEXT_SESSION_LIMIT, parent=sl["id"])
            st._audit(conn, "NEXT_SESSION_PLACED", child,
                      f"parent={sl['id']} limit={limit} qty={qty}")
        placed.append({"trade_id": tid, "order_id": child, "limit": str(limit), "qty": qty})

    if now >= session_open + CONVERT_AFTER:
        stale = conn.execute(
            "SELECT * FROM orders WHERE parent_order_id IS NOT NULL AND side = 'SELL' "
            "AND order_type = 'LIMIT' AND status IN ('PENDING', 'PARTIALLY_FILLED')").fetchall()
        for lim in stale:
            remainder = lim["qty"] - lim["filled_qty"]
            if remainder <= 0:
                continue
            with st._tx(conn):
                conn.execute("UPDATE orders SET status = 'CANCELLED', reason = 'CONVERTED_TO_MARKET',"
                             " updated_at_ms = ? WHERE id = ?", (ts, lim["id"]))
                mkt = _insert(conn, lim["trade_id"], "SELL", "MARKET", remainder, None, "DAY",
                              "PENDING", reason=NEXT_SESSION_MARKET, parent=lim["parent_order_id"])
                st._audit(conn, "NEXT_SESSION_CONVERTED", lim["id"],
                          f"market={mkt} remainder={remainder}")
            converted.append({"trade_id": lim["trade_id"], "limit_order": lim["id"],
                              "market_order": mkt, "remainder": remainder})
    return {"placed": placed, "converted": converted}


# ---------- exit all ----------

def exit_all(conn, trade_id: str) -> dict:
    """Cancel every active sell on the trade, then place one market sell for the whole position.

    One transaction: either every old sell is cancelled and the market sell exists, or nothing
    changes. The caller checks for a usable book first and applies the book to the new order.
    """
    open_q, _ = ledger.position(conn, trade_id)
    if open_q <= 0:
        raise ledger.LedgerError("no open position to exit")
    ts = st.now_ms()
    with st._tx(conn):
        active = conn.execute(
            "SELECT id FROM orders WHERE trade_id = ? AND side = 'SELL' "
            "AND status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED')", (trade_id,)).fetchall()
        cancelled = []
        for (oid,) in active:
            conn.execute("UPDATE orders SET status = 'CANCELLED', reason = 'EXIT_ALL', updated_at_ms = ?"
                         " WHERE id = ?", (ts, oid))
            st._audit(conn, "ORDER_CANCELLED", oid, "reason=EXIT_ALL")
            cancelled.append(oid)
        oid = _insert(conn, trade_id, "SELL", "MARKET", open_q, None, "DAY", "PENDING",
                      reason="EXIT_ALL")
        st._audit(conn, "EXIT_ALL", oid, f"qty={open_q} cancelled={cancelled}")
    return {"order_id": oid, "qty": open_q, "cancelled": cancelled}



# ---------- edit ----------

def _dec_eq(a, b) -> bool:
    """Text or Decimal prices compared by value: '3' and '3.00' are the same price."""
    if a is None or b is None:
        return a is None and b is None
    return Decimal(str(a)) == Decimal(str(b))


def _trailing_edit(order, gap: Decimal | None, last_price: Decimal | None):
    """High-water mark, gap and derived trigger for an edited trailing stop.

    The stored high is the anchor when the order already trails, so changing the gap moves the
    same stop instead of re-anchoring it to today's price. An order that was another kind until
    this edit has no high yet: it anchors at the live price.
    """
    if gap is None and order["trail_gap"] is not None:
        gap = Decimal(order["trail_gap"])
    if gap is None or gap <= 0:
        raise sp.StopError("a trailing stop needs a positive gap")
    high = Decimal(order["hwm_price"]) if order["hwm_price"] is not None else last_price
    if high is None:
        raise sp.StopError("no live price: a trailing stop needs a price to anchor to")
    return high, gap, sp.trailing_trigger(high, gap)


def edit_sell(conn, order_id: str, qty: int, *, kind: str, validity: str = "GTC",
              limit: Decimal | None = None, sl_kind: str | None = None,
              trigger: Decimal | None = None, last_price: Decimal | None = None,
              gap: Decimal | None = None) -> dict:
    """Edit an active sell. kind is LIMIT, MARKET or SL (SL needs sl_kind and, unless it trails,
    a trigger).

    Rules: qty is checked against the free shares (other sells are never changed). A partly
    filled order can only change qty, down to the filled amount. A fired stop cannot be edited.
    Switching kind is allowed (for example SL -> LIMIT), and the trigger is cleared then.

    TRAILING_GAP is edited by its gap: the trigger is re-derived from the stored high. A smaller
    gap raises the stop, so it passes the same "at or above the last price" refusal as any stop.
    """
    o = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if o is None:
        raise KeyError(f"unknown order {order_id}")
    if o["side"] != "SELL":
        raise ValueError("not a sell order")
    if o["status"] not in ACTIVE_SELL:
        raise ValueError(f"order is {o['status']}; only an active sell can be edited")
    if o["breached_on"] is not None:
        raise ValueError("stop breached: a next-session exit is scheduled; edit refused")
    if o["sl_kind"] is not None and o["triggered_at_ms"] is not None:
        raise ValueError("stop has fired and is selling: cancel it instead")
    filled = o["filled_qty"]
    cur_kind = "SL" if o["sl_kind"] else o["order_type"]

    new_gap = new_high = None
    if kind == "SL":
        if sl_kind not in sp.KINDS:
            raise ValueError("a stop-loss needs a rule: INTRADAY_HARD, CANDLE15_CLOSE, DAILY_CLOSE "
                             "or TRAILING_GAP")
        if sl_kind == sp.TRAILING:
            new_high, gap, trigger = _trailing_edit(o, gap, last_price)
            new_gap = gap
            # A smaller gap can raise the stop past the last price, which would fire on the next
            # tick: the same refusal every other stop path uses.
            check_not_breached(sl_kind, trigger, last_price, ledger.position(conn, o["trade_id"])[0])
        elif trigger is None or trigger <= 0:
            raise ValueError("a stop-loss needs a positive trigger price")
        new_type, new_limit, new_sl, new_trigger = "MARKET", None, sl_kind, trigger
        new_status = "WAITING_TRIGGER"
    elif kind == "LIMIT":
        if limit is None or limit <= 0:
            raise ValueError("a limit sell needs a positive limit price")
        new_type, new_limit, new_sl, new_trigger, new_status = "LIMIT", limit, None, None, "PENDING"
    elif kind == "MARKET":
        new_type, new_limit, new_sl, new_trigger, new_status = "MARKET", None, None, None, "PENDING"
    else:
        raise ValueError(f"unknown sell kind {kind}")

    if filled > 0:
        same = kind == cur_kind
        if same and kind == "SL":
            same = (sl_kind == o["sl_kind"] and _dec_eq(trigger, o["trigger_price"])
                    and _dec_eq(new_gap, o["trail_gap"]))
        elif same:
            same = kind != "LIMIT" or _dec_eq(limit, o["limit_price"])
        if not same:
            raise ValueError(f"partly filled ({filled}): only the quantity can change")
        new_status = o["status"]
    if qty <= 0 or qty < filled:
        raise ValueError(f"qty must be at least the filled quantity {filled}")

    if (kind == "SL" and sl_kind != sp.TRAILING and trigger is not None
            and not _dec_eq(trigger, o["trigger_price"])):
        # Same guard as setting a stop: sliding an existing stop up past the last price would
        # fire it on the next tick, which is an exit nobody asked for on an edit. An unchanged
        # trigger leaves the order exactly as risky as it already was, so it is not re-judged.
        check_not_breached(sl_kind, trigger, last_price, ledger.position(conn, o["trade_id"])[0])

    open_q, _ = ledger.position(conn, o["trade_id"])
    free = open_q - ledger.reserved_qty(conn, o["trade_id"], exclude_order=order_id)
    if qty > free:
        raise ValueError(f"qty {qty} exceeds free shares {free}")

    if kind == "SL" and filled == 0:
        other = conn.execute(
            "SELECT 1 FROM orders WHERE trade_id = ? AND id <> ? AND sl_kind IS NOT NULL "
            "AND status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED')",
            (o["trade_id"], order_id)).fetchone()
        if other is not None:
            raise ValueError("another stop-loss is already active on this trade")
        if sl_kind != sp.TRAILING:
            sp.validate_stop(sl_kind, trigger, _reference(conn, o["trade_id"], None), initial=False)

    ts = st.now_ms()
    # A stop keeps following later fills only while its quantity is unchanged and it stays a stop.
    follows = o["qty_follows_fill"] if (kind == "SL" and qty == o["qty"]) else 0
    with st._tx(conn):
        conn.execute(
            "UPDATE orders SET qty = ?, order_type = ?, limit_price = ?, sl_kind = ?, trigger_price = ?,"
            " status = ?, validity = ?, qty_follows_fill = ?, trail_gap = ?, hwm_price = ?,"
            " updated_at_ms = ? WHERE id = ?",
            (qty, new_type, None if new_limit is None else str(new_limit), new_sl,
             None if new_trigger is None else str(new_trigger), new_status, validity, follows,
             None if new_gap is None else str(new_gap),
             None if new_high is None else str(new_high), ts, order_id))
        st._audit(conn, "SELL_EDITED", order_id,
                  f"qty {o['qty']}->{qty} kind {cur_kind}->{kind} trigger {o['trigger_price']}->"
                  f"{new_trigger} limit {o['limit_price']}->{new_limit} status {o['status']}->"
                  f"{new_status} gap {o['trail_gap']}->{new_gap} high {o['hwm_price']}->{new_high}")
    return {"order_id": order_id, "status": new_status, "qty": qty, "order_type": new_type,
            "sl_kind": new_sl, "trigger_price": None if new_trigger is None else str(new_trigger),
            "limit_price": None if new_limit is None else str(new_limit), "validity": validity,
            "trail_gap": None if new_gap is None else str(new_gap),
            "high": None if new_high is None else str(new_high)}
