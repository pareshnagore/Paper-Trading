"""Check the trailing-stop migration against a COPY of a real database, then report what changed.

Read-only apart from the copy itself: migrates, counts rows, checks the foreign keys, then sets a
trailing stop on one real open position (on the copy) to prove the new columns and the widened
CHECK accept it.

Usage: copy the live database first, then run from the backend directory with the project's
interpreter:

    cp data/paper.db /tmp/paper-copy.db
    ../.venv/Scripts/python.exe ../scripts/migrate_copy_check.py /tmp/paper-copy.db
"""

import sqlite3
import sys
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve()
# Find the backend package: the repo checkout (scripts/ beside backend/), the VM layout
# (~/leap/backend), or a script dropped next to the backend directory.
for cand in (HERE.parents[1] / "backend", Path.home() / "leap" / "backend",
             HERE.parent / "backend", Path.cwd() / "backend", Path.cwd()):
    if (cand / "app" / "store" / "store.py").is_file():
        sys.path.insert(0, str(cand))
        break
else:
    raise SystemExit(f"app package not found near {HERE}")

DB = Path(sys.argv[1] if len(sys.argv) > 1
          else "C:/Users/pares/AppData/Local/hermes/cache/scratch/migtest/paper-copy.db")

from app.store import store as st  # noqa: E402
from app.store import sell_legs as sl  # noqa: E402
from app.store import ledger  # noqa: E402
from app.engine import stops as sp  # noqa: E402


def counts(c):
    out = {}
    for t in ("orders", "pending_stops", "executions", "trades"):
        out[t] = c.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    return out


raw = sqlite3.connect(str(DB))
raw.row_factory = sqlite3.Row
before = counts(raw)
old_sql = {t: raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
           for t in ("orders", "pending_stops")}
raw.close()

st.reset_schema_cache()
c = st.connect(DB)          # the migration runs here
after = counts(c)
checks = {
    "orders.check": "TRAILING_GAP" in c.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='orders'").fetchone()[0],
    "pending.check": "TRAILING_GAP" in c.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='pending_stops'").fetchone()[0],
    "orders.cols": [r[1] for r in c.execute("PRAGMA table_info(orders)") if r[1] in
                    ("trail_gap", "hwm_price")],
    "pending.cols": [r[1] for r in c.execute("PRAGMA table_info(pending_stops)")
                     if r[1] == "trail_gap"],
    "fk_check": c.execute("PRAGMA foreign_key_check").fetchall(),
    "indexes": [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='orders'")],
}

# A trailing stop on a real open position (on the copy only).
open_trades = [r[0] for r in c.execute("SELECT id FROM trades") if ledger.position(c, r[0])[0] > 0]
trial = None
if open_trades:
    tid = open_trades[0]
    qty, avg = ledger.position(c, tid)
    last = c.execute("SELECT price FROM executions WHERE trade_id = ? ORDER BY id DESC LIMIT 1",
                     (tid,)).fetchone()[0]
    res = sl.set_stop(c, tid, sp.TRAILING, gap=D("2"), last_price=D(last))
    fired = sl.activate_intraday(c, tid and c.execute(
        "SELECT instrument_key FROM trades WHERE id = ?", (tid,)).fetchone()[0], D(last) + D("5"), 1)
    row = c.execute("SELECT trigger_price, hwm_price, trail_gap, status FROM orders WHERE id = ?",
                    (res["order_id"],)).fetchone()
    trial = {"trade": tid, "qty": qty, "last": last, "set": res["trigger_price"],
             "after_quote_trigger": row["trigger_price"], "high": row["hwm_price"],
             "gap": row["trail_gap"], "status": row["status"], "fired": fired}
c.close()

print("rows before:", before)
print("rows after :", after)
print("same rows  :", before == after)
print("checks     :", checks)
print("trial      :", trial)
