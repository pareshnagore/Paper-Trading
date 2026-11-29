"""Session watcher: polls the backend through the open and close, logs what happened, and
writes one line per event to data/session_watch_<date>.log. Read-only; places no orders.

  python scripts/session_watch.py [--base http://127.0.0.1:8000]

Events recorded (IST):
  - session open detected (first frame received after 09:15)
  - feed stale (no frame for >FEED_MAX_AGE_MS during the session)
  - recording frame count, every 60 s
  - session close (15:30) and the final frame count
  - backend unreachable (any poll failure), with the error

It stops itself after 15:45 IST or on Ctrl+C.
"""
import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timedelta(hours=5, minutes=30)
ROOT = Path(__file__).resolve().parent.parent
POLL_S = 5


def now_ist() -> datetime:
    return datetime.now(timezone.utc) + IST


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=8) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    a = ap.parse_args()
    out = ROOT / "data" / f"session_watch_{now_ist():%Y%m%d}.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    fh = out.open("a", encoding="utf-8")

    def log(msg: str) -> None:
        line = f"{now_ist():%Y-%m-%d %H:%M:%S} IST  {msg}"
        print(line, flush=True)
        fh.write(line + "\n")
        fh.flush()

    log(f"watch start base={a.base}")
    was_fresh = None
    last_report = 0.0
    frames_at_close = None
    last_recording = None
    try:
        while True:
            t = now_ist()
            hm = (t.hour, t.minute)
            if hm >= (15, 45):
                log("watch end (past 15:45)")
                break
            in_session = (9, 15) <= hm < (15, 30) and t.weekday() < 5
            try:
                fs = get(a.base, "/feed/status")
            except Exception as e:  # noqa: BLE001
                log(f"BACKEND UNREACHABLE: {type(e).__name__}: {e}")
                time.sleep(POLL_S)
                continue
            fresh = bool(fs.get("runner_running")) and not fs.get("feed_stale")
            rec = fs.get("recording") or {}
            if fs.get("runner_running") and not fs.get("token_set"):
                log("WARN runner running without token_set")
            if in_session and fresh and was_fresh is not True:
                log(f"FEED LIVE (frames flowing; feed_age_ms={fs.get('feed_age_ms')})")
            if in_session and not fresh and was_fresh is True:
                log(f"FEED STALE during session (feed_age_ms={fs.get('feed_age_ms')})")
            if not in_session and hm >= (15, 30) and was_fresh is True and frames_at_close is None:
                frames_at_close = rec.get("frames")
                log(f"SESSION CLOSED; recording frames={frames_at_close} file={rec.get('file')}")
            if time.time() - last_report >= 60 and in_session:
                log(f"tick recording file={rec.get('file')} frames={rec.get('frames')} "
                    f"fresh={fresh} feed_age_ms={fs.get('feed_age_ms')}")
                last_report = time.time()
            if rec.get("file") != last_recording and last_recording is not None:
                log(f"recording file changed to {rec.get('file')}")
            last_recording = rec.get("file")
            if in_session:
                was_fresh = fresh
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        log("watch stopped by user")
    finally:
        fh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
