from app.feed.recorder import prune_recordings


def _make(d, name, size):
    (d / name).write_bytes(b"x" * size)


def test_removes_oldest_first_until_under_cap(tmp_path):
    _make(tmp_path, "20261125T010000Z.jsonl", 100)
    _make(tmp_path, "20261126T010000Z.jsonl", 100)
    _make(tmp_path, "20261127T010000Z.jsonl", 100)
    removed = prune_recordings(tmp_path, max_total_bytes=150, keep=tmp_path / "20261127T010000Z.jsonl")
    assert removed == ["20261125T010000Z.jsonl", "20261126T010000Z.jsonl"]
    assert [p.name for p in tmp_path.glob("*.jsonl")] == ["20261127T010000Z.jsonl"]


def test_never_removes_the_file_being_written(tmp_path):
    _make(tmp_path, "20261126T010000Z.jsonl", 500)
    new = tmp_path / "20261127T010000Z.jsonl"
    _make(tmp_path, new.name, 10)
    removed = prune_recordings(tmp_path, max_total_bytes=5, keep=new)
    assert removed == ["20261126T010000Z.jsonl"]
    assert new.exists()


def test_zero_cap_disables_pruning(tmp_path):
    _make(tmp_path, "20261125T010000Z.jsonl", 100)
    assert prune_recordings(tmp_path, max_total_bytes=0) == []
    assert (tmp_path / "20261125T010000Z.jsonl").exists()


def test_under_cap_removes_nothing(tmp_path):
    _make(tmp_path, "20261125T010000Z.jsonl", 100)
    assert prune_recordings(tmp_path, max_total_bytes=1000) == []
