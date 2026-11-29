"""NSE equity session window and trading-holiday calendar (IST).

Connection gate only: the worker connects and runs its heartbeat inside
09:15-15:30 IST on trading days. Matching is still gated by the feed's own
market_info status (session.py, NORMAL_OPEN). The two gates are independent;
a holiday missing from this list is caught by the feed status, not by this module.

Sources (2026 list, cross-checked): profitmart.in and insightpier.com, both
citing NSE circulars. NSE's own table did not load during research.
Re-verify against NSE circulars each December.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
OPEN_T = time(9, 15)
CLOSE_T = time(15, 30)

# NSE/BSE equity + F&O trading holidays, weekdays only (weekend dates omitted).
# Muhurat trading on Sun 8 Nov 2026 is a weekend special session and is not
# part of the regular window.
HOLIDAYS_2026: frozenset[date] = frozenset({
    date(2026, 1, 15),   # Maharashtra municipal corporation elections (InsightPier only)
    date(2026, 1, 26),   # Republic Day
    date(2026, 3, 3),    # Holi
    date(2026, 3, 26),   # Shri Ram Navami
    date(2026, 3, 31),   # Shri Mahavir Jayanti
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 5, 28),   # Bakri Id
    date(2026, 6, 26),   # Muharram
    date(2026, 9, 14),   # Ganesh Chaturthi
    date(2026, 10, 2),   # Mahatma Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 10),  # Diwali Balipratipada
    date(2026, 11, 24),  # Prakash Gurpurb Sri Guru Nanak Dev
    date(2026, 12, 25),  # Christmas
})

HOLIDAYS = {2026: HOLIDAYS_2026}


def _to_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("naive datetime; pass an aware datetime")
    return dt.astimezone(IST)


def is_trading_day(d: date) -> bool:
    if d.weekday() >= 5:
        return False
    holidays = HOLIDAYS.get(d.year)
    if holidays is None:
        # Unknown year: fail closed (no connection) rather than guess.
        raise ValueError(f"no holiday calendar loaded for {d.year}")
    return d not in holidays


def in_session(dt: datetime) -> bool:
    """True if dt falls in [09:15, 15:30) IST on a trading day."""
    local = _to_ist(dt)
    if not is_trading_day(local.date()):
        return False
    return OPEN_T <= local.time() < CLOSE_T


def session_close(dt: datetime) -> datetime:
    """15:30 IST on the trading day of dt. dt must be in session."""
    local = _to_ist(dt)
    return datetime.combine(local.date(), CLOSE_T, tzinfo=IST)


def last_cutoff_before(dt: datetime) -> datetime:
    """Most recent 15:30 IST trading-day close that is <= dt."""
    local = _to_ist(dt)
    d = local.date()
    for _ in range(366):
        if is_trading_day(d):
            cut = datetime.combine(d, CLOSE_T, tzinfo=IST)
            if cut <= local:
                return cut
        d -= timedelta(days=1)
    raise RuntimeError("no trading day found within a year; calendar missing")


def next_cutoff_after(dt: datetime) -> datetime:
    """First 15:30 IST trading-day close strictly after dt."""
    local = _to_ist(dt)
    d = local.date()
    for _ in range(366):
        if is_trading_day(d):
            cut = datetime.combine(d, CLOSE_T, tzinfo=IST)
            if cut > local:
                return cut
        d += timedelta(days=1)
    raise RuntimeError("no trading day found within a year; calendar missing")


def next_open(dt: datetime) -> datetime:
    """The next 09:15 IST opening strictly after dt (dt may be in session)."""
    local = _to_ist(dt)
    d = local.date()
    if is_trading_day(d) and local.time() < OPEN_T:
        return datetime.combine(d, OPEN_T, tzinfo=IST)
    d += timedelta(days=1)
    for _ in range(366):
        if is_trading_day(d):
            return datetime.combine(d, OPEN_T, tzinfo=IST)
        d += timedelta(days=1)
    raise RuntimeError("no trading day found within a year; calendar missing")
