"""15:30 cutoff: DAY orders expire, GTC orders survive, sweep is idempotent."""

from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app.engine.matching import OrderType, Side
from app.feed import market_hours as mh
from app.store import cutoff
from app.store import store as st
from tests.conftest import KEY



@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "paper.db"
    c = st.connect(p)
    st.register_instrument(c, KEY, "NSE", "RELIANCE", D("0.05"))
    pid = st.create_portfolio(c, "Momentum", D("500000"))
    tid = st.create_trade(c, pid, KEY)
    c.close()
    return p, tid


def _place(p, tid, validity, created_ms=None):
    c = st.connect(p)
    oid = st.place_order(c, tid, Side.BUY, OrderType.LIMIT, 10, D("1400.00"), validity)
    if created_ms is not None:
        c.execute("UPDATE orders SET created_at_ms = ? WHERE id = ?", (created_ms, oid))
    c.close()
    return oid


def _status(p, oid):
    c = st.connect(p)
    s = c.execute("SELECT status, reason FROM orders WHERE id = ?", (oid,)).fetchone()
    c.close()
    return tuple(s)


def _ms(dt):
    return int(dt.timestamp() * 1000)


CUT = datetime(2026, 11, 23, 15, 30, tzinfo=mh.IST)


def test_day_order_placed_before_cutoff_expires(db):
    p, tid = db
    oid = _place(p, tid, "DAY", created_ms=_ms(CUT - timedelta(hours=2)))
    expired = cutoff.sweep(p, CUT)
    assert expired == [oid]
    assert _status(p, oid) == ("EXPIRED", "DAY_ORDER_CUTOFF")


def test_gtc_order_is_kept(db):
    p, tid = db
    oid = _place(p, tid, "GTC", created_ms=_ms(CUT - timedelta(hours=2)))
    assert cutoff.sweep(p, CUT) == []
    assert _status(p, oid) == ("PENDING", None)


def test_sweep_is_idempotent(db):
    p, tid = db
    _place(p, tid, "DAY", created_ms=_ms(CUT - timedelta(hours=2)))
    assert len(cutoff.sweep(p, CUT)) == 1
    assert cutoff.sweep(p, CUT) == []


def test_order_placed_after_cutoff_is_not_expired(db):
    p, tid = db
    # Created after the cutoff, e.g. next session's order placed in advance.
    oid = _place(p, tid, "DAY", created_ms=_ms(CUT + timedelta(minutes=5)))
    assert cutoff.sweep(p, CUT) == []
    assert _status(p, oid) == ("PENDING", None)


def test_partial_fill_kept_and_status_expired(db):
    p, tid = db
    oid = _place(p, tid, "DAY", created_ms=_ms(CUT - timedelta(hours=2)))
    c = st.connect(p)
    c.execute("UPDATE orders SET status='PARTIALLY_FILLED', filled_qty=4 WHERE id=?", (oid,))
    c.close()
    cutoff.sweep(p, CUT)
    c = st.connect(p)
    row = c.execute("SELECT status, filled_qty FROM orders WHERE id=?", (oid,)).fetchone()
    c.close()
    assert (row[0], row[1]) == ("EXPIRED", 4)


def test_startup_sweep_uses_last_cutoff_when_down_at_1530(db):
    p, tid = db
    oid = _place(p, tid, "DAY", created_ms=_ms(CUT - timedelta(hours=2)))
    # Restart at 10:00 next morning: the last cutoff is the 23 Nov 15:30 one.
    restart = datetime(2026, 11, 25, 10, 0, tzinfo=mh.IST)  # 24 Nov is a holiday
    cutoff.startup_sweep(p, restart)
    assert _status(p, oid)[0] == "EXPIRED"


def test_cutoff_helpers_skip_holidays():
    # Mon 23 Nov 15:30 is a cutoff; Tue 24 Nov is a holiday, so the cutoff after 23 Nov is Wed 25 Nov.
    assert mh.next_cutoff_after(CUT) == datetime(2026, 11, 25, 15, 30, tzinfo=mh.IST)
    assert mh.last_cutoff_before(datetime(2026, 11, 24, 12, 0, tzinfo=mh.IST)) == CUT
