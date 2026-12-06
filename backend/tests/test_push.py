"""Push notifications: outbox dedupe, delivery, token health, watcher events, fill hook."""

import datetime as dt
from decimal import Decimal

import pytest

from app.eod.scheduler import day_summary
from app.feed import market_hours as mh
from app.push import fcm, outbox
from app.push import watcher as push_watcher
from app.store import store as st
from tests.test_matching import RELIANCE_1442

D = Decimal
KEY = "NSE_EQ|INE002A01018"


def ist(day: str, hour: int, minute: int = 0):
    y, m, d = (int(x) for x in day.split("-"))
    return dt.datetime(y, m, d, hour, minute, tzinfo=mh.IST)


def ms(d) -> int:
    return int(d.timestamp() * 1000)


@pytest.fixture()
def conn(tmp_path):
    c = st.connect(tmp_path / "paper.db")
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    yield c
    c.close()


@pytest.fixture()
def trade(conn):
    pid = st.create_portfolio(conn, "Momentum", D("500000"))
    return st.create_trade(conn, pid, KEY, setup="Breakout", thesis="test")


# ---------- outbox ----------


def test_emit_is_idempotent_on_its_dedupe_key(conn):
    assert outbox.emit(conn, "FILL", "FILL:1", "t", "b") is True
    assert outbox.emit(conn, "FILL", "FILL:1", "t", "b") is False
    assert len(outbox.pending(conn)) == 1


def test_drain_sends_once_and_marks_sent(conn):
    outbox.register_token(conn, "tok_1")
    outbox.emit(conn, "FILL", "FILL:1", "title", "body")
    sent = []

    def sender(token, title, body, data):
        sent.append((token, title))
        return True, None

    in_session = ist("2026-12-07", 10)
    assert outbox.drain_once(conn, sender=sender, now=in_session) == 1
    assert sent == [("tok_1", "title")]
    assert outbox.pending(conn) == []          # no repeat
    assert outbox.drain_once(conn, sender=sender, now=in_session) == 0


def test_unregistered_token_is_marked_dead(conn):
    outbox.register_token(conn, "tok_dead")
    outbox.emit(conn, "FILL", "FILL:1", "title", "body")
    outbox.drain_once(conn, sender=lambda *a: (False, "UNREGISTERED"), now=ist("2026-12-07", 10))
    assert outbox.live_tokens(conn) == []
    assert outbox.pending(conn) != []          # the event is still unsent, nothing to send it to


def test_a_failing_send_is_retried_then_given_up(conn):
    outbox.register_token(conn, "tok_1")
    outbox.emit(conn, "FILL", "FILL:1", "title", "body")
    for _ in range(outbox.MAX_ATTEMPTS):
        outbox.drain_once(conn, sender=lambda *a: (False, "HTTP 500"), now=ist("2026-12-07", 10))
    assert outbox.pending(conn) == []          # attempts exhausted: not retried for ever
    row = conn.execute("SELECT attempts, last_error FROM push_events").fetchone()
    assert row["attempts"] == outbox.MAX_ATTEMPTS and row["last_error"] == "HTTP 500"


def test_trading_events_wait_for_the_session(conn, monkeypatch):
    outbox.register_token(conn, "tok_1")
    outbox.emit(conn, "FILL", "FILL:1", "title", "body")
    outbox.emit(conn, "EOD", "EOD:2026-12-07", "summary", "body")
    monkeypatch.setattr(outbox, "in_session", lambda now=None: False)
    sent = []
    outbox.drain_once(conn, sender=lambda t, ti, b, d: (sent.append(ti), (True, None))[1],
                      now=ist("2026-12-07", 20))
    assert sent == ["summary"]                  # the fill waits, the day summary does not


def test_disabled_transport_sends_nothing(conn, monkeypatch):
    monkeypatch.delenv("LEAP_FCM_PROJECT", raising=False)
    assert fcm.enabled() is False
    outbox.register_token(conn, "tok_1")
    outbox.emit(conn, "EOD", "EOD:2026-12-07", "t", "b")
    assert outbox.drain_once(conn, now=ist("2026-12-07", 20)) == 0


def test_registering_again_revives_a_dead_token(conn):
    outbox.register_token(conn, "tok_1")
    outbox.mark_token_dead(conn, "tok_1")
    assert outbox.live_tokens(conn) == []
    outbox.register_token(conn, "tok_1")
    assert outbox.live_tokens(conn) == ["tok_1"]


# ---------- fill hook ----------


def test_a_fill_writes_a_push_event(conn, trade):
    oid = st.place_order(conn, trade, st.Side.BUY, st.OrderType.MARKET, 100, None)
    st.apply_snapshot(conn, oid, RELIANCE_1442)
    rows = conn.execute("SELECT kind, dedupe_key, title, body FROM push_events ORDER BY id").fetchall()
    fills = conn.execute("SELECT COUNT(*) FROM executions").fetchone()[0]
    assert len(rows) == fills                     # one push per fill
    assert all(r["kind"] == "FILL" for r in rows)
    assert rows[0]["title"].startswith("BUY filled: RELIANCE")
    assert "Momentum" in rows[0]["body"]


# ---------- watcher ----------


def _buy(conn, trade, qty=20, price="250", when=None):
    ts = ms(when or ist("2026-12-07", 10))
    conn.execute(
        "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity, status,"
        " filled_qty, created_at_ms, updated_at_ms) VALUES (?,?, 'BUY', 'MARKET', ?, NULL, 'GTC',"
        " 'FILLED', ?, ?, ?)", (f"or_b_{trade}", trade, qty, qty, ts, ts))
    conn.execute(
        "INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id, level_index,"
        " exchange_ts_ms, receive_ts_ms, created_at_ms) VALUES (?,?, 'BUY', ?, ?, 's1', 0, ?, ?, ?)",
        (f"or_b_{trade}", trade, price, qty, ts, ts, ts))


def test_unprotected_position_pushes_once_per_day(conn, trade):
    _buy(conn, trade)
    day = ist("2026-12-07", 10)
    assert push_watcher.scan(conn, now=day) == 1
    assert push_watcher.scan(conn, now=day) == 0        # no repeat
    keys = [r[0] for r in conn.execute("SELECT dedupe_key FROM push_events")]
    assert keys == ["PROTECT:%s:2026-12-07" % trade]
    # the same condition on a later day is a new event
    assert push_watcher.scan(conn, now=ist("2026-12-08", 10)) == 1


def test_a_stop_on_the_position_silences_the_watcher(conn, trade):
    from app.store import sell_legs

    _buy(conn, trade)
    sell_legs.set_stop(conn, trade, kind="INTRADAY_HARD", trigger=D("240"))
    assert push_watcher.scan(conn, now=ist("2026-12-07", 10)) == 0


def test_expired_exit_pushes_after_the_close_only(conn, trade):
    _buy(conn, trade)
    cutoff = ist("2026-12-07", 15, 30)
    conn.execute(
        "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity, status,"
        " filled_qty, reason, created_at_ms, updated_at_ms) VALUES ('or_x', ?, 'SELL', 'LIMIT', 20,"
        " '260', 'DAY', 'EXPIRED', 0, 'DAY_ORDER_CUTOFF', ?, ?)",
        (trade, ms(ist("2026-12-07", 10)), ms(cutoff) + 1))
    # during the session the expiry sweep does not run (the no-stop buzz is a different event)
    push_watcher.scan(conn, now=ist("2026-12-07", 11))
    assert conn.execute("SELECT COUNT(*) FROM push_events WHERE kind = 'EXPIRED'").fetchone()[0] == 0
    # after the close it does, once
    assert push_watcher.scan(conn, now=ist("2026-12-07", 16, 45)) >= 1
    expired = [r[0] for r in conn.execute(
        "SELECT dedupe_key FROM push_events WHERE kind = 'EXPIRED'")]
    assert expired == ["EXPIRED:or_x"]


# ---------- EOD summary ----------


def test_day_summary_counts_fills_charges_and_open_positions(conn, trade):
    _buy(conn, trade)
    from app.store import charges as charge_store

    charge_store.record_for_trade(conn, trade)
    body = day_summary(conn, "2026-12-07")
    assert "Momentum: 1 fills" in body
    assert "1 open" in body and "no stop" in body
    assert "₹24" in body          # buy-side charges on 5,000: 20 + 0.17 + 0.01 + 3.63
