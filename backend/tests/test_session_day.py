"""Exchange-day rule: stale prior-day depth must not reach the matcher."""

import datetime as dt

from app.feed.freshness import IST_OFFSET_MS, is_current_session_quote

DAY = 86_400_000
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def ist_ms(y, mo, d, h=0, mi=0, s=0, ms=0):
    t = dt.datetime(y, mo, d, h, mi, s, ms * 1000, tzinfo=IST)
    return int(t.timestamp() * 1000)


def test_same_ist_day_is_current():
    ex = ist_ms(2026, 11, 19, 9, 0, 0)
    rx = ist_ms(2026, 11, 19, 9, 0, 2)
    assert is_current_session_quote(ex, rx)


def test_previous_day_exchange_timestamp_is_rejected():
    # Observed 19 Nov 09:00 IST: quotes stamped 18 Nov 15:59 IST
    rx = ist_ms(2026, 11, 19, 9, 0, 1)
    ex = ist_ms(2026, 11, 18, 15, 59, 33)
    assert not is_current_session_quote(ex, rx)


def test_midnight_ist_boundary():
    midnight = ist_ms(2026, 11, 19, 0, 0, 0)
    assert is_current_session_quote(midnight, midnight)
    assert not is_current_session_quote(midnight - 1, midnight)
