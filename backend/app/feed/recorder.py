"""Raw feed recorder: append every websocket frame, with receive time, to a JSONL file.

Replay (later) reads these files back through the same adapter, so the matching
engine sees exactly what arrived, in the same order. One file per session/day.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path


class FrameRecorder:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")
        self.frames = 0

    def write(self, raw: bytes, receive_ts_ms: int) -> None:
        self._fh.write(json.dumps({
            "recv_ms": receive_ts_ms,
            "raw_b64": base64.b64encode(raw).decode("ascii"),
        }) + "\n")
        # Flush per frame: the feed is a few frames per second, and a live reader (or a crash)
        # must see every frame already written, not a buffered tail.
        self._fh.flush()
        self.frames += 1

    def flush(self) -> None:
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


def prune_recordings(directory: str | Path, max_total_bytes: int, keep: str | Path | None = None) -> list[str]:
    """Delete the oldest recording files until the folder is under max_total_bytes.

    Never deletes `keep` (the file about to be written). Returns the names removed.
    Files are ordered by name: names are UTC stamps, so name order is time order.
    """
    if max_total_bytes <= 0:
        return []
    d = Path(directory)
    keep_name = Path(keep).name if keep is not None else None
    files = sorted(d.glob("*.jsonl"), key=lambda p: p.name)
    total = sum(p.stat().st_size for p in files)
    removed: list[str] = []
    for p in files:
        if total <= max_total_bytes:
            break
        if p.name == keep_name:
            continue
        size = p.stat().st_size
        p.unlink()
        total -= size
        removed.append(p.name)
    return removed


def read_frames(path: str | Path):
    """Yield (raw_bytes, receive_ts_ms) in file order."""
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            yield base64.b64decode(r["raw_b64"]), int(r["recv_ms"])
