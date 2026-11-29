"""Price rule (app/feed/prices.py): live within 60 s, else today's last trade as close, never yesterday.

Times are built from a fixed IST day so the tests do not depend on the wall clock.
"""

from decimal import Decimal as D

from app.feed import prices as P
from tests.test_api import client  # noqa: F401  (fixture)
from app.feed.freshness import IST_OFFSET_MS

DAY = 86_400_000
D0 = 20_000 * DAY - IST_OFFSET_MS          # 00:00 IST of an arbitrary trading day
TODAY_10 = D0 + 10 * 3600_000              # 10:00 IST today
YESTERDAY_1530 = D0 - DAY + 15 * 3600_000 + 30 * 60_000
SEC = 1000


def test_feed_tick_within_60s_is_live():
    p = P.resolve(TODAY_10 + 30 * SEC, (D("350"), TODAY_10), None)
    assert p.price == D("350") and p.status == "live" and p.source == "feed"


def test_feed_drop_rest_within_60s_is_live_rest():
    now = TODAY_10 + 90 * SEC
    old_feed = (D("349"), TODAY_10 - 120 * SEC)     # feed tick 3.5 min old: not live
    rest = {"ltp": "350.10", "last_trade_ms": now - 20 * SEC}
    p = P.resolve(now, old_feed, rest)
    assert p.price == D("350.10") and p.status == "live" and p.source == "rest"


def test_feed_drop_no_recent_trade_keeps_todays_last_as_close():
    now = TODAY_10 + 10 * 60 * SEC                  # 10:10
    last = TODAY_10 + 2 * 60 * SEC                  # last trade 10:02, same day
    p = P.resolve(now, (D("350"), last), None)
    assert p.price == D("350") and p.status == "close"


def test_market_closed_uses_todays_close_not_yesterday():
    now = TODAY_10 + 6 * 3600_000                   # 16:00 today, market closed
    today_close = D0 + 15 * 3600_000 + 29 * 60_000  # 15:29 today
    rest = {"ltp": "350.65", "last_trade_ms": today_close}
    p = P.resolve(now, None, rest)
    assert p.price == D("350.65") and p.status == "close"


def test_saturday_with_feed_off_shows_friday_close():
    """Saturday, feed off, REST gives Friday's last trade: that is the latest close, shown."""
    now = TODAY_10                                  # 10:00 on a non-trading day
    rest = {"ltp": "350.65", "last_trade_ms": YESTERDAY_1530}
    p = P.resolve(now, None, rest)
    assert p.price == D("350.65") and p.status == "close"


def test_sunday_after_friday_close_still_shows_friday_close():
    """Tomorrow (Sunday), feed still off: Friday's close, not blank, not an older day."""
    now = D0 + DAY + 11 * 3600_000                  # Sunday 11:00 IST
    friday_close = YESTERDAY_1530                   # Friday 15:30 IST
    p = P.resolve(now, None, {"ltp": "350.65", "last_trade_ms": friday_close})
    assert p.price == D("350.65") and p.status == "close"


def test_newest_trade_wins_between_rest_and_feed_close():
    """Feed tick from 15:20 and REST last trade at 15:29: the 15:29 trade is the close."""
    now = D0 + DAY + 11 * 3600_000
    feed = (D("350.00"), D0 + 15 * 3600_000 + 20 * 60_000)
    rest = {"ltp": "350.65", "last_trade_ms": D0 + 15 * 3600_000 + 29 * 60_000}
    p = P.resolve(now, feed, rest)
    assert p.price == D("350.65") and p.source == "rest"


def test_no_trade_on_record_is_none():
    assert P.resolve(TODAY_10, None, {"ltp": None, "last_trade_ms": None}) is None


def test_no_feed_no_rest_is_none():
    assert P.resolve(TODAY_10, None, None) is None


def test_rest_without_trade_time_is_not_used():
    rest = {"ltp": "350", "last_trade_ms": None}
    assert P.resolve(TODAY_10, None, rest) is None


def test_live_window_boundary_is_60_seconds():
    edge = P.resolve(TODAY_10 + 60 * SEC, (D("1"), TODAY_10), None)
    past = P.resolve(TODAY_10 + 61 * SEC, (D("1"), TODAY_10), None)
    assert edge.status == "live"
    assert past.status == "close"


# --- API level: Watchlist and Positions use the same rule -------------------------------

def test_watchlist_row_has_price_and_debug_fields(client, monkeypatch):
    from app import api
    from app.feed import upstox_rest
    now = int(__import__("time").time() * 1000)
    monkeypatch.setattr(upstox_rest, "quotes", lambda tok, keys: {
        "NSE_EQ|INE467B01029": {"ltp": "3500.5", "prev_close": "3400", "change": "100.5",
                                     "change_pct": "2.96", "last_trade_ms": now}})
    client.post("/session/token", json={"token": "f" * 40})
    client.post("/watchlists/Value/items", json={"symbol": "TCS"})
    row = [x for x in client.get("/watchlists/Value/quotes").json()["quotes"]
           if x["symbol"] == "TCS"][0]
    assert row["ltp"] == "3500.5"
    assert row["price_status"] == "live" and row["price_source"] == "rest"


def test_watchlist_prefers_fresh_feed_over_rest(client, monkeypatch):
    from app import api
    from app.feed import upstox_rest
    from app.feed.marks import MarkBook
    now = int(__import__("time").time() * 1000)
    monkeypatch.setattr(upstox_rest, "quotes", lambda tok, keys: {
        "NSE_EQ|INE467B01029": {"ltp": "100", "last_trade_ms": now - 5_000}})
    client.post("/session/token", json={"token": "f" * 40})  # resets the mark book, so set marks after
    api._State.marks = MarkBook(max_age_ms=10**12)
    api._State.marks.update("NSE_EQ|INE467B01029", D("3510"), now)
    client.post("/watchlists/Value/items", json={"symbol": "TCS"})
    row = [x for x in client.get("/watchlists/Value/quotes").json()["quotes"]
           if x["symbol"] == "TCS"][0]
    assert row["ltp"] == "3510" and row["price_source"] == "feed"


def test_mid_session_watchlist_add_subscribes_on_live_runner(client, monkeypatch):
    from app import api
    added = []

    class _Runner:
        def add_keys(self, keys):
            added.extend(keys)
    monkeypatch.setattr(api._State, "runner", _Runner())
    r = client.post("/watchlists/Value/items", json={"symbol": "INDHOTEL"})
    assert r.status_code == 200
    assert added == ["NSE_EQ|INE053A01029"]


def test_mid_session_trade_add_subscribes_even_without_watchlist(client, monkeypatch):
    from app import api
    added = []

    class _Runner:
        def add_keys(self, keys):
            added.extend(keys)
    monkeypatch.setattr(api._State, "runner", _Runner())
    client.post("/trades", json={"portfolio": "Value", "instrument_key": "NSE_EQ|INE647O01011",
                                 "symbol": "ABFRL"})
    assert added == ["NSE_EQ|INE647O01011"]


def test_subscribe_failure_does_not_fail_the_add(client, monkeypatch):
    from app import api

    class _Broken:
        def add_keys(self, keys):
            raise RuntimeError("socket gone")
    monkeypatch.setattr(api._State, "runner", _Broken())
    r = client.post("/watchlists/Value/items", json={"symbol": "INDHOTEL"})
    assert r.status_code == 200
