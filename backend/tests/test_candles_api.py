"""The chart's candles endpoint and the Upstox candle plumbing behind it.

No network here: `bars_for` is replaced, and the pure helpers are tested directly.
"""

import datetime as dt
import time
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from app import api
from app.feed import upstox_candles as uc
from app.feed.marks import MarkBook
from tests.conftest import KEY


def _bar(ts_ms: int, price: str = "100", vol: int = 10) -> dict:
    return {"t": ts_ms, "o": price, "h": price, "l": price, "c": price, "v": vol}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api._State, "db_path", tmp_path / "paper.db")
    monkeypatch.setattr(api._State, "token", "t" * 40)
    monkeypatch.setattr(api._State, "runner", None)
    monkeypatch.setattr(api._State, "marks", MarkBook())
    monkeypatch.setattr(api, "FeedRunner", type("_NoFeed", (), {
        "__init__": lambda s, *a, **k: None, "start": lambda s: None}))
    monkeypatch.setattr(api.FeedHealth, "last_frame_ms", int(time.time() * 1000))
    api._reset_candles_cache()
    with TestClient(api.app) as c:
        yield c


def test_no_token_means_no_chart(client, monkeypatch):
    monkeypatch.setattr(api._State, "token", None)
    r = client.get(f"/candles/{KEY}")
    assert r.status_code == 401
    assert "token" in r.json()["detail"]


def test_daily_candles_come_from_upstox(client, monkeypatch):
    today = int(time.time() * 1000)
    rows = [_bar(today - 86_400_000 * (3 - i)) for i in range(3)]
    seen = {}

    def fake_bars_for(token, key, interval, bars, before=None):
        seen.update(token=token, key=key, interval=interval, bars=bars, before=before)
        return rows

    monkeypatch.setattr(api.upstox_candles, "bars_for", fake_bars_for)
    body = client.get(f"/candles/{KEY}?interval=day&bars=60").json()
    assert body["source"] == "upstox-rest"
    assert body["interval"] == "day"
    assert [b["c"] for b in body["bars"]] == ["100", "100", "100"]
    assert seen["bars"] == 60 and seen["interval"] == "day" and seen["before"] is None
    assert seen["token"] == "t" * 40


def test_live_mark_moves_the_bar_in_progress(client, monkeypatch):
    """Today's last bar follows the live price; a finished session's bars never change."""
    marks = api._State.marks
    assert marks is not None
    marks.update(KEY, D("1410"), int(time.time() * 1000))
    rows = [_bar(uc._ts_ms("2026-12-18T15:15:00+05:30"), "1400")]
    rows.append(_bar(uc._ts_ms(f"{uc.today_ist().isoformat()}T09:15:00+05:30"), "1405"))
    monkeypatch.setattr(api.upstox_candles, "bars_for",
                        lambda *a, **k: [dict(b) for b in rows])
    body = client.get(f"/candles/{KEY}?interval=15m&bars=2").json()
    assert body["live_from_mark"] is True
    # The historical bar is untouched; the live price closes today's bar.
    assert body["bars"][0]["c"] == "1400"
    assert body["bars"][1]["c"] == "1410"
    assert body["bars"][1]["h"] == "1410"


def test_no_mark_leaves_bars_alone(client, monkeypatch):
    rows = [_bar(uc._ts_ms(f"{uc.today_ist().isoformat()}T09:15:00+05:30"), "1405")]
    monkeypatch.setattr(api.upstox_candles, "bars_for", lambda *a, **k: rows)
    body = client.get(f"/candles/{KEY}?interval=15m&bars=1").json()
    assert body["live_from_mark"] is False
    assert body["bars"][0]["c"] == "1405"


def test_rejected_token_passes_through(client, monkeypatch):
    def boom(*a, **k):
        raise uc.UpstoxError(401, "token rejected by Upstox (expired or invalid)")

    monkeypatch.setattr(api.upstox_candles, "bars_for", boom)
    r = client.get(f"/candles/{KEY}")
    assert r.status_code == 401
    assert "rejected" in r.json()["detail"]


@pytest.mark.parametrize("query", ["interval=1m", "interval=day&bars=0", "interval=day&bars=9999",
                                   "interval=day&before=not-a-date"])
def test_bad_parameters_are_refused(client, query):
    assert client.get(f"/candles/{KEY}?{query}").status_code == 422


def test_a_second_identical_request_is_served_from_the_cache(client, monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return [_bar(int(time.time() * 1000), "100")]

    monkeypatch.setattr(api.upstox_candles, "bars_for", fake)
    client.get(f"/candles/{KEY}?interval=day&bars=30")
    client.get(f"/candles/{KEY}?interval=day&bars=30")
    assert len(calls) == 1


def test_fresh_skips_the_cache(client, monkeypatch):
    """An explicit refresh must reach the broker even inside the cache window."""
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return [_bar(int(time.time() * 1000), "100")]

    monkeypatch.setattr(api.upstox_candles, "bars_for", fake)
    client.get(f"/candles/{KEY}?interval=day&bars=30")
    client.get(f"/candles/{KEY}?interval=day&bars=30&fresh=true")
    assert len(calls) == 2


# ---- the pure helpers ----

def test_days_back_respects_upstox_range_caps():
    """1-15 minute intervals are capped at a month per request, 16-300 at a quarter."""
    assert uc._days_back("5m", 375) <= 31
    assert uc._days_back("15m", 3000) == 31
    assert uc._days_back("75m", 3000) <= 92
    assert uc._days_back("day", 60) < 3650


def test_apply_live_ignores_a_finished_session():
    finished = [_bar(uc._ts_ms("2026-12-18T15:15:00+05:30"), "1400")]
    out = uc.apply_live([dict(b) for b in finished], D("9999"))
    assert out[0]["c"] == "1400"


def test_apply_live_widens_the_range_only_as_needed():
    today = uc.today_ist().isoformat()
    bar = {"t": uc._ts_ms(f"{today}T09:15:00+05:30"), "o": "100", "h": "102", "l": "98",
           "c": "101", "v": 5}
    up = uc.apply_live([dict(bar)], D("110"))[0]
    assert (up["h"], up["l"], up["c"]) == ("110", "98", "110")
    down = uc.apply_live([dict(bar)], D("90"))[0]
    assert (down["h"], down["l"], down["c"]) == ("102", "90", "90")


def test_unknown_interval_is_a_value_error():
    with pytest.raises(ValueError):
        uc.bars_for("t" * 40, KEY, "1m", 10)


def test_bars_for_merges_sources_and_keeps_the_newest(monkeypatch):
    """History and intraday rows for the same minute collapse to one, the intraday copy winning."""
    stamp = uc._ts_ms(f"{uc.today_ist().isoformat()}T09:15:00+05:30")
    monkeypatch.setattr(uc, "_history", lambda *a, **k: [
        {"t": stamp - 900_000, "o": "1", "h": "1", "l": "1", "c": "1", "v": 1},
        {"t": stamp, "o": "1", "h": "1", "l": "1", "c": "1", "v": 1}])
    monkeypatch.setattr(uc, "_intraday", lambda *a, **k: [
        {"t": stamp, "o": "2", "h": "2", "l": "2", "c": "2", "v": 2}])
    bars = uc.bars_for("t" * 40, KEY, "15m", 10)
    assert [b["c"] for b in bars] == ["1", "2"]
    assert bars[0]["t"] < bars[1]["t"]


def test_the_daily_frame_also_asks_for_todays_forming_bar(monkeypatch):
    """The historical endpoint has no bar for a session still running; without the intraday call
    the newest daily candle would be yesterday's."""
    asked = []
    yesterday = uc._ts_ms("2026-12-18T00:00:00+05:30")
    today = uc._ts_ms(f"{uc.today_ist().isoformat()}T00:00:00+05:30")
    monkeypatch.setattr(uc, "_history", lambda *a, **k: [
        {"t": yesterday, "o": "1", "h": "2", "l": "1", "c": "2", "v": 5},
        {"t": today, "o": "2", "h": "3", "l": "2", "c": "3", "v": 1}])
    monkeypatch.setattr(uc, "_intraday",
                        lambda *a, **k: (asked.append(a[2]), [
                            {"t": today, "o": "2", "h": "9", "l": "2", "c": "9", "v": 7}])[1])
    bars = uc.bars_for("t" * 40, KEY, "day", 5)
    assert asked == ["day"], "the day interval must reach the intraday endpoint"
    assert bars[-1]["c"] == "9" and bars[-1]["v"] == 7, "the running bar wins"


def test_intraday_stamp_to_epoch():
    # 2026-12-18 09:15 IST checked independently: 1797565500 s since the epoch.
    assert uc._ts_ms("2026-12-18T09:15:00+05:30") == 1797565500000
