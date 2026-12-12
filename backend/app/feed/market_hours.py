"""NSE equity session window and trading-holiday calendar (IST).

Connection gate only: the worker connects and runs its heartbeat inside
09:15-15:30 IST on trading days. Matching is still gated by the feed's own
market_info status (session.py, NORMAL_OPEN). The two gates are independent;
a holiday missing from this list is caught by the feed status, not by this module.

Sources (2026 list, cross-checked): profitmart.in and insightpier.com, both
citing NSE circulars. NSE's own table did not load during research.
The 2027 set is tentative: no NSE circular exists yet, so it is built from
published tentative lists (see the comment above it). Re-verify against NSE
circulars each December, and replace the tentative year as soon as the
official list appears.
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

# 2027 is TENTATIVE. NSE has not published its 2027 circular yet (checked 12 Dec 2026);
# this is built from published tentative lists: the source article
# (choiceindia.com, stock-market-holidays-2027) cross-checked against eqmint, pocketful,
# smarteduguide and myalgoai. They agree on every date here except the two marked below.
# Replace with the official list when the circular appears, and diff it against this set.
#
# Why it matters: a year with no calendar makes is_trading_day raise, so the feed, the
# 15:20 reminder and the EOD scheduler all skip the day. A wrong holiday costs one lost
# trading day; a missing one leaves the app running against a closed exchange.
HOLIDAYS_2027_TENTATIVE: frozenset[date] = frozenset({
    date(2027, 1, 26),   # Republic Day (Tuesday) - certain
    date(2027, 3, 10),   # Id-ul-Fitr (Wednesday) - moon sighting, may shift by a day
    date(2027, 3, 22),   # Holi (Monday) - UNCERTAIN: some lists say 23 Mar; 2026 precedent
                         # was the Holika Dahan day, which is 22 Mar here
    date(2027, 3, 26),   # Good Friday (Friday) - certain
    date(2027, 4, 14),   # Dr. Ambedkar Jayanti (Wednesday) - absent from one list, present
                         # in every other and in NSE's own 2026 calendar
    date(2027, 4, 15),   # Shri Ram Navami (Thursday)
    date(2027, 4, 19),   # Shri Mahavir Jayanti (Monday)
    date(2027, 5, 17),   # Bakri Id (Monday) - moon sighting
    date(2027, 6, 16),   # Muharram (Wednesday) - moon sighting
    date(2027, 10, 29),  # Diwali Laxmi Pujan (Friday) - a Muhurat session is possible and is
                         # not modelled, as in 2026
})
# Every other 2027 occasion falls on a weekend and so needs no entry: Maha Shivaratri 6 Mar,
# Maharashtra Day 1 May, Independence Day 15 Aug, Ganesh Chaturthi 4 Sep, Gandhi Jayanti 2 Oct,
# Dussehra 9 Oct, Diwali Balipratipada 30 Oct, Guru Nanak Jayanti 14 Nov, Christmas 25 Dec.

HOLIDAYS = {2026: HOLIDAYS_2026, 2027: HOLIDAYS_2027_TENTATIVE}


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


def walk_to(local: datetime, target: time, *, strict: bool, forward: bool = True,
            days: int = 366) -> datetime:
    """First trading-day datetime at `target` after (strict) or at-or-after `local`.

    One walk behind every open/close lookup: forward for "next", backward for "last", with a day
    bound so a missing calendar raises instead of spinning.
    """
    step = timedelta(days=1) if forward else timedelta(days=-1)
    d = local.date()
    for _ in range(days):
        if is_trading_day(d):
            cand = datetime.combine(d, target, tzinfo=IST)
            # Forward looks for the first one after `local`, backward the last one before it;
            # strict means the boundary itself does not count.
            if forward:
                ok = cand > local if strict else cand >= local
            else:
                ok = cand < local if strict else cand <= local
            if ok:
                return cand
        d += step
    raise RuntimeError(f"no trading day found within {days} days; calendar missing")


def last_cutoff_before(dt: datetime) -> datetime:
    """Most recent 15:30 IST trading-day close that is <= dt."""
    return walk_to(_to_ist(dt), CLOSE_T, strict=False, forward=False)


def next_cutoff_after(dt: datetime) -> datetime:
    """First 15:30 IST trading-day close strictly after dt."""
    return walk_to(_to_ist(dt), CLOSE_T, strict=True)


def next_open(dt: datetime) -> datetime:
    """The next 09:15 IST opening strictly after dt (dt may be in session)."""
    return walk_to(_to_ist(dt), OPEN_T, strict=True)
