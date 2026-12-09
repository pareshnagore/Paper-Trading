"""Consistent online backup of the live paper-trading database (the service keeps writing).

Uses sqlite3's backup API, so a WAL-mode database is copied as one consistent snapshot instead of
three drifting files.

Usage (on the VM, with the project's own interpreter):

    ~/leap/.venv/bin/python /tmp/vm_backup_db.py ~/leap/data/paper.db \
        ~/leap/data/backup/paper-before-<tag>.db
"""

import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()

c = sqlite3.connect(dst_path)
try:
    counts = {t: c.execute(f"select count(*) from {t}").fetchone()[0]
              for t in ("orders", "pending_stops", "executions", "trades")}
    print("backup:", dst_path)
    print("rows  :", counts)
    print("check :", c.execute("pragma integrity_check").fetchone()[0])
finally:
    c.close()
