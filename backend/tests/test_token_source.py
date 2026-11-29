import json

from app import api
from app.feed.token_source import MIN_VALID_MS, read_token_file

NOW = 1_800_000_000_000  # fixed clock, epoch ms


def _write(tmp_path, data):
    p = tmp_path / "upstox_access_token.json"
    p.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")
    return p


def test_valid_token_is_returned(tmp_path):
    p = _write(tmp_path, {"access_token": "tok-abc", "expires_at": NOW + 3 * 3600 * 1000})
    assert read_token_file(p, NOW) == "tok-abc"


def test_expired_token_is_refused(tmp_path):
    p = _write(tmp_path, {"access_token": "tok", "expires_at": NOW - 1})
    assert read_token_file(p, NOW) is None


def test_token_inside_the_ten_minute_margin_is_refused(tmp_path):
    p = _write(tmp_path, {"access_token": "tok", "expires_at": NOW + MIN_VALID_MS - 1000})
    assert read_token_file(p, NOW) is None


def test_token_just_outside_the_margin_is_accepted(tmp_path):
    p = _write(tmp_path, {"access_token": "tok", "expires_at": NOW + MIN_VALID_MS + 1000})
    assert read_token_file(p, NOW) == "tok"


def test_missing_file_returns_none(tmp_path):
    assert read_token_file(tmp_path / "nope.json", NOW) is None


def test_half_written_json_returns_none(tmp_path):
    p = _write(tmp_path, '{"access_token": "tok", "expi')
    assert read_token_file(p, NOW) is None


def test_missing_or_wrong_fields_return_none(tmp_path):
    assert read_token_file(_write(tmp_path, {"expires_at": NOW + 10**9}), NOW) is None
    assert read_token_file(_write(tmp_path, {"access_token": "", "expires_at": NOW + 10**9}), NOW) is None
    assert read_token_file(_write(tmp_path, {"access_token": "t", "expires_at": "soon"}), NOW) is None
    assert read_token_file(_write(tmp_path, {"access_token": "t", "expires_at": True}), NOW) is None
    assert read_token_file(_write(tmp_path, ["not", "a", "dict"]), NOW) is None


def test_sync_applies_a_new_token_once(tmp_path, monkeypatch):
    p = _write(tmp_path, {"access_token": "tok-1", "expires_at": NOW + 3 * 3600 * 1000})
    applied = []
    monkeypatch.setattr(api, "_apply_token", lambda t: (applied.append(t), setattr(api._State, "token", t)))
    monkeypatch.setattr(api._State, "token", None)
    assert api.sync_token_from_file(p, now_ms=NOW) == "applied"
    assert api.sync_token_from_file(p, now_ms=NOW) == "unchanged"
    assert applied == ["tok-1"]


def test_sync_applies_a_replacement_token(tmp_path, monkeypatch):
    p = _write(tmp_path, {"access_token": "tok-1", "expires_at": NOW + 3 * 3600 * 1000})
    applied = []
    monkeypatch.setattr(api, "_apply_token", lambda t: (applied.append(t), setattr(api._State, "token", t)))
    monkeypatch.setattr(api._State, "token", None)
    api.sync_token_from_file(p, now_ms=NOW)
    _write(tmp_path, {"access_token": "tok-2", "expires_at": NOW + 24 * 3600 * 1000})
    assert api.sync_token_from_file(p, now_ms=NOW) == "applied"
    assert applied == ["tok-1", "tok-2"]


def test_sync_does_nothing_for_an_expired_file(tmp_path, monkeypatch):
    p = _write(tmp_path, {"access_token": "old", "expires_at": NOW - 1})
    applied = []
    monkeypatch.setattr(api, "_apply_token", lambda t: applied.append(t))
    monkeypatch.setattr(api._State, "token", None)
    assert api.sync_token_from_file(p, now_ms=NOW) == "none"
    assert applied == []
