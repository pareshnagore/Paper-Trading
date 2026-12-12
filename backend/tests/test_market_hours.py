"""Session window and holiday calendar (IST). Pure logic, no network."""

from datetime import date, datetime, timedelta

import pytest

from app.feed import market_hours as mh

IST = mh.IST


def dt(y, m, d, hh=0, mm=0, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=IST)


def test_weekday_regular_day_is_trading():
    assert mh.is_trading_day(date(2026, 11, 23))  # Monday


def test_weekend_is_not_trading():
    assert not mh.is_trading_day(date(2026, 11, 22))  # Sunday


def test_listed_holidays_are_not_trading():
    assert not mh.is_trading_day(date(2026, 1, 26))   # Republic Day
    assert not mh.is_trading_day(date(2026, 11, 10))  # Diwali Balipratipada
    assert not mh.is_trading_day(date(2026, 12, 25))  # Christmas


def test_muhurat_sunday_is_not_regular_session():
    # Muhurat is a special one-hour session outside the regular window; not modelled here.
    assert not mh.in_session(dt(2026, 11, 8, 18, 0))


def test_unknown_year_fails_closed():
    with pytest.raises(ValueError):
        mh.is_trading_day(date(2028, 1, 4))


def test_2027_calendar_is_loaded_and_blocks_the_known_holidays():
    """A missing year would make every 2027 day raise, so the year must be present."""
    assert not mh.is_trading_day(date(2027, 1, 26))    # Republic Day, Tuesday
    assert not mh.is_trading_day(date(2027, 4, 14))    # Ambedkar Jayanti, Wednesday
    assert not mh.is_trading_day(date(2027, 10, 29))   # Diwali, Friday


def test_2027_neighbouring_days_still_trade():
    assert mh.is_trading_day(date(2027, 1, 25))        # Monday
    assert mh.is_trading_day(date(2027, 1, 27))        # Wednesday
    assert mh.is_trading_day(date(2027, 4, 16))        # Friday after Ram Navami


def test_2027_next_open_walks_over_two_consecutive_holidays():
    # Ambedkar Jayanti (Wed 14) then Ram Navami (Thu 15): the next open is Friday 16.
    nxt = mh.next_open(dt(2027, 4, 13, 16, 0))
    assert nxt == dt(2027, 4, 16, 9, 15)


@pytest.mark.parametrize("when, expected", [
    (dt(2026, 11, 23, 9, 14, 59), False),
    (dt(2026, 11, 23, 9, 15, 0), True),
    (dt(2026, 11, 23, 15, 29, 59), True),
    (dt(2026, 11, 23, 15, 30, 0), False),   # close is exclusive
    (dt(2026, 11, 22, 11, 0), False),       # Sunday
    (dt(2026, 11, 24, 11, 0), False),       # Prakash Gurpurb holiday (Tue)
])
def test_in_session_boundaries(when, expected):
    assert mh.in_session(when) is expected


def test_in_session_converts_from_utc():
    # 04:00 UTC on Mon 23 Nov = 09:30 IST
    assert mh.in_session(datetime(2026, 11, 23, 4, 0, tzinfo=mh.timezone.utc))


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        mh.in_session(datetime(2026, 11, 23, 10, 0))


def test_session_close_is_1530_same_day():
    assert mh.session_close(dt(2026, 11, 23, 10, 0)) == dt(2026, 11, 23, 15, 30)


def test_next_open_before_open_same_day():
    assert mh.next_open(dt(2026, 11, 23, 8, 0)) == dt(2026, 11, 23, 9, 15)


def test_next_open_after_close_skips_weekend():
    # Friday 27 Nov after close -> Monday 30 Nov 09:15
    assert mh.next_open(dt(2026, 11, 27, 16, 0)) == dt(2026, 11, 30, 9, 15)


def test_next_open_skips_holiday_and_weekend():
    # Fri 25 Dec 2026 is Christmas; Thu 24 Dec is open -> after close on 24 Dec, next is Mon 28 Dec
    assert mh.next_open(dt(2026, 12, 24, 16, 0)) == dt(2026, 12, 28, 9, 15)


def test_next_open_during_session_is_next_trading_day():
    # Mon 23 Nov in session -> Tue 24 Nov is a holiday -> Wed 25 Nov 09:15
    assert mh.next_open(dt(2026, 11, 23, 10, 0)) == dt(2026, 11, 25, 9, 15)
