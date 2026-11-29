"""Index events, session gating, and recorder round-trip. Real captured frames."""

import json
from decimal import Decimal
from pathlib import Path

from app.feed.adapter import IndexEvent, StatusEvent, parse_frame
from app.feed.recorder import FrameRecorder, read_frames
from app.feed.session import SessionState

FIX = Path(__file__).parent / "fixtures"


def _rows(name):
    import base64
    for line in (FIX / name).read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        yield base64.b64decode(r["raw_b64"]), r["recv_ns"] // 1_000_000


def test_nifty_frame_is_index_event_with_decimal_ltp():
    evs = [e for raw, ms in _rows("nifty_frames.jsonl") for e in parse_frame(raw, ms)]
    idx = [e for e in evs if isinstance(e, IndexEvent)]
    assert idx, "no index events parsed"
    assert idx[0].instrument_key == "NSE_INDEX|Nifty 50"
    assert isinstance(idx[0].ltp, Decimal) and idx[0].ltp > 1000


def test_session_matchable_only_when_normal_open():
    s = SessionState()
    assert not s.matchable
    s.apply_status({"NSE_EQ": "PRE_OPEN_START"}, 1)
    assert not s.matchable
    s.apply_status({"NSE_EQ": "NORMAL_OPEN"}, 2)
    assert s.matchable
    s.apply_status({"NSE_EQ": "CLOSING_START"}, 3)
    assert not s.matchable
    assert [st for _, st in s.history] == ["PRE_OPEN_START", "NORMAL_OPEN", "CLOSING_START"]


def test_session_ignores_frames_without_our_segment():
    s = SessionState()
    s.apply_status({"NSE_FO": "NORMAL_OPEN"}, 1)
    assert s.status is None and not s.matchable


def test_recorder_round_trip_preserves_bytes_and_order(tmp_path):
    rows = list(_rows("reliance_frames.jsonl"))
    path = tmp_path / "rec.jsonl"
    rec = FrameRecorder(path)
    for raw, ms in rows:
        rec.write(raw, ms)
    rec.close()
    back = list(read_frames(path))
    assert back == rows
