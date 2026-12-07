"""Regression: fills must keep working after _migrate_order_triggers rebuilds `orders`.

The migration renames `orders` to `orders_old`, rebuilds it, and drops `orders_old`. SQLite rewrites
the foreign keys of tables that reference `orders` (executions, processed_snapshots) to point at
`orders_old`. Those references then dangle, and every fill fails with
"no such table: main.orders_old". The matcher logs the exception and continues, so the order
silently never fills. This reproduces the live database shape: an old-shape `orders` table with
fill-history tables referencing it, then the migration.
"""

import sqlite3

from app.store import store as st
from tests.conftest import KEY

OLD_ORDERS = """
CREATE TABLE orders (
    id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL REFERENCES trades(id),
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type TEXT NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
    qty INTEGER NOT NULL CHECK (qty > 0),
    limit_price TEXT,
    validity TEXT NOT NULL CHECK (validity IN ('GTC', 'DAY')),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'PARTIALLY_FILLED', 'FILLED',
                                           'CANCELLED', 'EXPIRED', 'REJECTED')),
    filled_qty INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
    reason TEXT,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL))
)
"""

EXECUTIONS = """
CREATE TABLE executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id TEXT NOT NULL REFERENCES orders(id),
    trade_id TEXT NOT NULL REFERENCES trades(id),
    side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    price TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    snapshot_id TEXT NOT NULL,
    level_index INTEGER NOT NULL CHECK (level_index >= 0),
    exchange_ts_ms INTEGER NOT NULL,
    receive_ts_ms INTEGER NOT NULL,
    created_at_ms INTEGER NOT NULL,
    UNIQUE (order_id, snapshot_id, level_index)
)
"""

PROCESSED = """
CREATE TABLE processed_snapshots (
    order_id TEXT NOT NULL REFERENCES orders(id),
    snapshot_id TEXT NOT NULL,
    processed_at_ms INTEGER NOT NULL,
    PRIMARY KEY (order_id, snapshot_id)
)
"""


def _live_shape_db():
    c = sqlite3.connect(":memory:", isolation_level=None)
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("CREATE TABLE trades (id TEXT PRIMARY KEY)")
    c.execute("INSERT INTO trades VALUES ('tr_1')")
    c.execute(OLD_ORDERS)
    c.execute("INSERT INTO orders (id, trade_id, side, order_type, qty, limit_price, validity,"
              " status, filled_qty, created_at_ms, updated_at_ms)"
              " VALUES ('or_1', 'tr_1', 'BUY', 'LIMIT', 100, '903', 'GTC', 'PENDING', 0, 1, 1)")
    c.execute(EXECUTIONS)
    c.execute(PROCESSED)
    return c


def test_migration_leaves_no_dangling_references():
    c = _live_shape_db()
    st._migrate_order_triggers(c)
    dangling = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE sql LIKE '%orders_old%'")]
    assert dangling == [], f"tables still reference orders_old: {dangling}"


def test_fill_rows_insert_after_migration():
    c = _live_shape_db()
    st._migrate_order_triggers(c)
    # The exact writes apply_snapshot makes for a fill. Foreign keys are enforced.
    c.execute("INSERT INTO executions (order_id, trade_id, side, price, qty, snapshot_id, level_index,"
              " exchange_ts_ms, receive_ts_ms, created_at_ms)"
              " VALUES ('or_1', 'tr_1', 'BUY', '901.95', 34, 's1', 0, 1, 1, 1)")
    c.execute("INSERT INTO processed_snapshots (order_id, snapshot_id, processed_at_ms)"
              " VALUES ('or_1', 's1', 1)")
    assert c.execute("SELECT COUNT(*) FROM executions").fetchone()[0] == 1
