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


def read_frames(path: str | Path):
    """Yield (raw_bytes, receive_ts_ms) in file order."""
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            r = json.loads(line)
            yield base64.b64decode(r["raw_b64"]), int(r["recv_ms"])
