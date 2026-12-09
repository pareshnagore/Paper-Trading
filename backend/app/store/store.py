"""SQLite store for paper orders and executions.

One write path: apply_snapshot() runs in a single transaction and either
records every fill for a snapshot or nothing. Re-processing the same snapshot
for the same order is a no-op (idempotency).
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from decimal import Decimal
from pathlib import Path

from app.engine.matching import DepthSnapshot, OrderType, Side, book_refusal, match_order

log = logging.getLogger("store")

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def now_ms() -> int:
    return time.time_ns() // 1_000_000


# Paths whose schema and migrations have already been applied in this process. Every quote and
# every request opens a connection; replaying the DDL and eight migration probes on each open was
# pure bookkeeping on the hot path.
_schema_ready: set[str] = set()


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), isolation_level=None)  # explicit BEGIN/COMMIT
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # per-connection, must be set every open
    key = str(Path(db_path).resolve())
    if key not in _schema_ready:
        _ensure_schema(conn)
        _schema_ready.add(key)
    return conn


def reset_schema_cache() -> None:
    """Forget which paths are already migrated.

    Only needed by tests that rewrite a schema behind the store's back (simulating an old
    install); a running process never migrates the same file twice by design.
    """
    _schema_ready.clear()


def _ensure_schema(conn: sqlite3.Connection) -> None:
    """Create and migrate the schema. Idempotent, so running it twice is harmless."""
    # WAL is a property of the database file, not the connection: setting it once is enough and
    # it costs ~2.5 ms per attempt, which every open used to pay.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    _migrate_stop_kinds(conn)
    _migrate_order_triggers(conn)
    _migrate_watchlist_position(conn)
    _migrate_sl_orders(conn)
    _migrate_order_qty_follows(conn)
    _migrate_trailing_stops(conn)
    _migrate_portfolio_max_positions(conn)
    _ensure_sl_index(conn)
    _migrate_trade_status(conn)
    _migrate_dp_basis(conn)
    from app.store import charges as charge_store
    charge_store.backfill(conn)  # one-time, flagged in schema_meta; fills charge themselves


def _migrate_watchlist_position(conn: sqlite3.Connection) -> None:
    """Add watchlist_items.position (display order) to databases created before it. Idempotent.

    Existing rows keep alphabetical order as their starting positions, so the list looks the same
    until the user drags something.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(watchlist_items)")}
    if "position" in cols:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE watchlist_items ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        for name in {r[0] for r in conn.execute("SELECT DISTINCT watchlist_name FROM watchlist_items")}:
            rows = conn.execute("SELECT instrument_key FROM watchlist_items WHERE watchlist_name = ? "
                                "ORDER BY symbol", (name,)).fetchall()
            for i, (key,) in enumerate(rows):
                conn.execute("UPDATE watchlist_items SET position = ? WHERE watchlist_name = ? "
                             "AND instrument_key = ?", (i, name, key))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migrate_stop_kinds(conn: sqlite3.Connection) -> None:
    """Widen stop_rules.kind to include CANDLE15_CLOSE on databases created before it.

    CREATE TABLE IF NOT EXISTS does not change an existing table, so the CHECK constraint
    must be rebuilt. Rows, versions and supersede links are copied unchanged.
    Idempotent: does nothing once the new constraint is present.
    """
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='stop_rules'").fetchone()
    if row is None or "CANDLE15_CLOSE" in row[0]:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE stop_rules RENAME TO stop_rules_old")
        conn.execute("DROP TRIGGER IF EXISTS stop_rules_no_update")
        conn.execute("""CREATE TABLE stop_rules (
            id TEXT PRIMARY KEY,
            trade_id TEXT NOT NULL REFERENCES trades(id),
            version INTEGER NOT NULL CHECK (version >= 1),
            kind TEXT NOT NULL CHECK (kind IN ('INTRADAY_HARD', 'DAILY_CLOSE', 'CANDLE15_CLOSE')),
            stop_price TEXT NOT NULL,
            superseded_by TEXT,
            created_at_ms INTEGER NOT NULL,
            UNIQUE (trade_id, version))""")
        conn.execute("INSERT INTO stop_rules SELECT * FROM stop_rules_old")
        conn.execute("DROP TABLE stop_rules_old")
        conn.execute("""CREATE TRIGGER stop_rules_no_update BEFORE UPDATE OF kind, stop_price, version, trade_id
            ON stop_rules BEGIN
            SELECT RAISE(ABORT, 'stop_rules are versioned; insert a new version instead');
            END""")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migrate_order_triggers(conn: sqlite3.Connection) -> None:
    """Add WAITING_TRIGGER status and trigger_price to orders on databases created before them.

    CREATE TABLE IF NOT EXISTS does not change an existing table, so the table is rebuilt.
    Rows are copied unchanged (the new column defaults to NULL). Idempotent: does nothing once
    the new status is in the table definition.
    """
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='orders'").fetchone()
    if row is None or "WAITING_TRIGGER" in row[0]:
        return
    # Rebuild by creating orders_new, copying, dropping orders, then renaming orders_new into place.
    # Do NOT rename orders to orders_old: SQLite rewrites every foreign key that references orders
    # (executions, processed_snapshots) to the old name, and dropping that table breaks every fill.
    conn.execute("PRAGMA foreign_keys = OFF")  # required for the table rebuild (SQLite procedure)
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""CREATE TABLE orders_new (
            id TEXT PRIMARY KEY,
            trade_id TEXT NOT NULL REFERENCES trades(id),
            side TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
            order_type TEXT NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
            qty INTEGER NOT NULL CHECK (qty > 0),
            limit_price TEXT,
            validity TEXT NOT NULL CHECK (validity IN ('GTC', 'DAY')),
            status TEXT NOT NULL CHECK (status IN
                ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED', 'FILLED',
                 'CANCELLED', 'EXPIRED', 'REJECTED')),
            filled_qty INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
            reason TEXT,
            created_at_ms INTEGER NOT NULL,
            updated_at_ms INTEGER NOT NULL,
            trigger_price TEXT,
            CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL)),
            CHECK (trigger_price IS NULL OR (side = 'BUY' AND order_type = 'LIMIT'
                AND status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED',
                               'FILLED', 'CANCELLED', 'EXPIRED', 'REJECTED'))))""")
        conn.execute("INSERT INTO orders_new (id, trade_id, side, order_type, qty, limit_price, validity,"
                     " status, filled_qty, reason, created_at_ms, updated_at_ms)"
                     " SELECT id, trade_id, side, order_type, qty, limit_price, validity,"
                     " status, filled_qty, reason, created_at_ms, updated_at_ms FROM orders")
        conn.execute("DROP TABLE orders")
        conn.execute("ALTER TABLE orders_new RENAME TO orders")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders(trade_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")



def _migrate_sl_orders(conn: sqlite3.Connection) -> None:
    """Rebuild orders with the sell-leg columns, then convert active stops into SL orders.

    Runs once. Gate: the sl_kind column is absent. Steps, in one transaction:
      1. rebuild `orders` with the schema.sql definition (foreign keys off for the rebuild);
      2. each active stop_rules row on a trade with an open position -> a WAITING_TRIGGER SL
         sell order for the open quantity;
      3. each active stop on a trade with no position -> a pending_stops row (protection that
         becomes an order when the position opens).
    Refuses (raises) if a stop has in-flight next-session or EOD state, so such a stop is never
    converted silently. Stop history stays in stop_rules as read-only audit.
    """
    import re
    from app.store import ledger

    cols = {r[1] for r in conn.execute("PRAGMA table_info(orders)")}
    if "sl_kind" in cols:
        return
    ddl = re.search(r"CREATE TABLE IF NOT EXISTS orders \(.*?\n\);", SCHEMA_PATH.read_text(encoding="utf-8"),
                    re.S)
    if ddl is None:
        raise RuntimeError("orders DDL not found in schema.sql")
    new_ddl = ddl.group(0).replace("CREATE TABLE IF NOT EXISTS orders (", "CREATE TABLE orders_new (")
    old_cols = ", ".join(r[1] for r in conn.execute("PRAGMA table_info(orders)"))

    conn.execute("PRAGMA foreign_keys = OFF")  # required for the table rebuild (SQLite procedure)
    conn.execute("BEGIN IMMEDIATE")
    try:
        busy = conn.execute(
            "SELECT r.id, r.trade_id, t.status FROM stop_rules r JOIN stop_triggers t "
            "ON t.stop_rule_id = r.id WHERE r.superseded_by IS NULL AND t.status = 'EXIT_SCHEDULED' "
            "GROUP BY r.id").fetchall()
        if busy:
            raise RuntimeError(f"stops with an in-flight next-session exit cannot migrate: {busy}")
        conn.execute("DROP INDEX IF EXISTS idx_orders_trade")
        conn.execute("DROP INDEX IF EXISTS idx_orders_status")
        conn.execute(new_ddl)
        conn.execute(f"INSERT INTO orders_new ({old_cols}) SELECT {old_cols} FROM orders")
        conn.execute("DROP TABLE orders")
        conn.execute("ALTER TABLE orders_new RENAME TO orders")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders(trade_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")

        now = now_ms()
        stops = conn.execute(
            "SELECT id, trade_id, kind, stop_price FROM stop_rules WHERE superseded_by IS NULL").fetchall()
        for rid, tid, kind, price in stops:
            qty, _ = ledger.position(conn, tid)
            if qty > 0:
                oid = f"or_{uuid.uuid4().hex[:8]}"
                conn.execute(
                    "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity,"
                    " status, filled_qty, reason, created_at_ms, updated_at_ms, trigger_price, sl_kind)"
                    " VALUES (?, ?, 'SELL', 'MARKET', ?, NULL, 'GTC', 'WAITING_TRIGGER', 0,"
                    " 'MIGRATED_FROM_STOP_RULE', ?, ?, ?, ?)",
                    (oid, tid, qty, now, now, price, kind))
                conn.execute("INSERT INTO audit_log(ts_ms, event, entity_id, detail) VALUES (?,?,?,?)",
                             (now, "SL_MIGRATED", oid, f"stop_rule={rid} kind={kind} qty={qty} "
                                                       f"trigger={price}"))
            else:
                conn.execute(
                    "INSERT INTO pending_stops(trade_id, sl_kind, trigger_price, planned_entry,"
                    " created_at_ms) VALUES (?, ?, ?, NULL, ?)", (tid, kind, price, now))
                conn.execute("INSERT INTO audit_log(ts_ms, event, entity_id, detail) VALUES (?,?,?,?)",
                             (now, "SL_MIGRATED", tid, f"stop_rule={rid} kind={kind} pending_entry"))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"foreign key check failed after SL migration: {bad[:5]}")


def _migrate_order_qty_follows(conn: sqlite3.Connection) -> None:
    """Add orders.qty_follows_fill on databases created before it. Idempotent.

    Existing stops default to 0: a stop already sized stays as it is, so the fix never resizes
    a position that was protected before the upgrade.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(orders)")}
    if "qty_follows_fill" in cols:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE orders ADD COLUMN qty_follows_fill INTEGER NOT NULL DEFAULT 0")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _migrate_trailing_stops(conn: sqlite3.Connection) -> None:
    """Widen the stop-kind CHECK and add the trailing columns on orders and pending_stops.

    A CHECK constraint cannot be altered in place, so both tables are rebuilt from schema.sql the
    safe way: create <table>_new, copy the shared columns, drop the old table, rename the new one
    into place (never rename the live table: SQLite rewrites the child foreign keys to the backup
    name). Rows keep every value they had; the trailing columns start NULL. Idempotent: nothing to
    do once both definitions accept TRAILING_GAP.
    """
    import re

    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    stale = []
    for table in ("orders", "pending_stops"):
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name = ?",
                           (table,)).fetchone()
        if row is not None and "TRAILING_GAP" not in row[0]:
            stale.append(table)
    if not stale:
        return

    def current_ddl(table: str) -> str:
        m = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", schema, re.S)
        if m is None:
            raise RuntimeError(f"{table} DDL not found in schema.sql")
        return m.group(0).replace(f"CREATE TABLE IF NOT EXISTS {table} (",
                                  f"CREATE TABLE {table}_new (")

    old_cols = {t: [r[1] for r in conn.execute(f"PRAGMA table_info({t})")] for t in stale}
    conn.execute("PRAGMA foreign_keys = OFF")  # required for the table rebuild (SQLite procedure)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for table in stale:
            conn.execute(current_ddl(table))
            shared = [c for c in old_cols[table]
                      if c in {r[1] for r in conn.execute(f"PRAGMA table_info({table}_new)")}]
            cols = ", ".join(shared)
            conn.execute(f"INSERT INTO {table}_new ({cols}) SELECT {cols} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
            if table == "orders":
                # Dropping a table drops its indexes. uq_one_active_sl is recreated right after by
                # _ensure_sl_index; these two belong to the table itself.
                conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_trade ON orders(trade_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    bad = conn.execute("PRAGMA foreign_key_check").fetchall()
    if bad:
        raise RuntimeError(f"foreign key check failed after the trailing-stop migration: {bad[:5]}")


def _migrate_portfolio_max_positions(conn: sqlite3.Connection) -> None:
    """Add portfolios.max_positions on databases created before it. Idempotent.

    Existing portfolios get NULL (no cap), so nothing changes for them. The cap is set on the row
    that needs it, never inferred from a name in code.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(portfolios)")}
    if "max_positions" in cols:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE portfolios ADD COLUMN max_positions INTEGER "
                     "CHECK (max_positions IS NULL OR max_positions > 0)")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _ensure_sl_index(conn: sqlite3.Connection) -> None:
    """At most one active stop-loss SELL per trade. Idempotent; runs after the migrations."""
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_one_active_sl ON orders(trade_id) "
                 "WHERE sl_kind IS NOT NULL AND status IN ('WAITING_TRIGGER', 'PENDING', "
                 "'PARTIALLY_FILLED')")


def sync_trade(conn: sqlite3.Connection, trade_id: str) -> None:
    """Rewrite the cached trade columns from executions: status, open_qty, avg_cost, P&L, closed_at.

    Status: PENDING = never filled, OPEN = shares held, CLOSED = fully sold (closed_at_ms set).
    Caller owns the transaction. Executions stay the only source; these columns are a cache.
    """
    from app.store import ledger
    open_q, avg, realised, closed_at = ledger.trade_book(conn, trade_id)
    filled_any = conn.execute("SELECT 1 FROM executions WHERE trade_id = ? LIMIT 1",
                              (trade_id,)).fetchone() is not None
    if open_q > 0:
        status = "OPEN"
    elif filled_any:
        status = "CLOSED"
    else:
        status = "PENDING"
    conn.execute(
        "UPDATE trades SET status = ?, open_qty = ?, avg_cost = ?, realized_gross = ?, "
        "closed_at_ms = ? WHERE id = ?",
        (status, open_q, None if avg is None else str(avg), str(realised),
         closed_at if status == "CLOSED" else None, trade_id))


def _migrate_trade_status(conn: sqlite3.Connection) -> None:
    """One-time repair: rewrite every trade's cached status and P&L from executions.

    Runs once per database (schema_meta flag). Trades that had fills but were left PENDING,
    with realized_gross 0, are corrected here.
    """
    if conn.execute("SELECT 1 FROM schema_meta WHERE key = 'trade_status_synced'").fetchone():
        return
    with _tx(conn):
        for (tid,) in conn.execute("SELECT id FROM trades").fetchall():
            sync_trade(conn, tid)
        conn.execute("INSERT INTO schema_meta(key, value) VALUES ('trade_status_synced', '1')")


def _migrate_dp_basis(conn: sqlite3.Connection) -> None:
    """One-time repair: DP charge lines recorded the instrument key (NSE_EQ|INE...), not the symbol.

    The line is read by a person, so the stored text is rewritten to the symbol once. New rows are
    written with the symbol already (store/charges.record_for_trade).
    """
    if conn.execute("SELECT 1 FROM schema_meta WHERE key = 'dp_basis_symbol'").fetchone():
        return
    with _tx(conn):
        conn.execute(
            "UPDATE charges SET basis = 'depository, ' || COALESCE("
            "  (SELECT i.symbol FROM instruments i WHERE i.instrument_key = charges.instrument_key),"
            "  charges.instrument_key) || ' ' || day "
            "WHERE kind = 'DP' AND basis LIKE '%NSE_%'")
        conn.execute("INSERT INTO schema_meta(key, value) VALUES ('dp_basis_symbol', '1')")


def _audit(conn: sqlite3.Connection, event: str, entity_id: str | None, detail: str) -> None:
    conn.execute(
        "INSERT INTO audit_log(ts_ms, event, entity_id, detail) VALUES (?, ?, ?, ?)",
        (now_ms(), event, entity_id, detail),
    )


def create_portfolio(conn, name: str, initial_capital: Decimal,
                     max_positions: int | None = None) -> str:
    pid = f"pf_{uuid.uuid4().hex[:8]}"
    with _tx(conn):
        conn.execute(
            "INSERT INTO portfolios(id, name, initial_capital, max_positions, created_at_ms)"
            " VALUES (?, ?, ?, ?, ?)",
            (pid, name, str(initial_capital), max_positions, now_ms()),
        )
        _audit(conn, "PORTFOLIO_CREATED", pid,
               f"name={name} capital={initial_capital} max_positions={max_positions}")
    return pid


def register_instrument(conn, instrument_key: str, exchange: str, symbol: str,
                        tick_size: Decimal, lot_size: int = 1) -> None:
    with _tx(conn):
        conn.execute(
            "INSERT OR REPLACE INTO instruments(instrument_key, exchange, symbol, tick_size, lot_size)"
            " VALUES (?, ?, ?, ?, ?)",
            (instrument_key, exchange, symbol, str(tick_size), lot_size),
        )


def create_trade(conn, portfolio_id: str, instrument_key: str,
                 setup: str | None = None, thesis: str | None = None) -> str:
    tid = f"tr_{uuid.uuid4().hex[:8]}"
    with _tx(conn):
        conn.execute(
            "INSERT INTO trades(id, portfolio_id, instrument_key, setup, thesis, status, created_at_ms)"
            " VALUES (?, ?, ?, ?, ?, 'PENDING', ?)",
            (tid, portfolio_id, instrument_key, setup, thesis, now_ms()),
        )
        _audit(conn, "TRADE_CREATED", tid, f"portfolio={portfolio_id} instrument={instrument_key}")
    return tid


def place_order(conn, trade_id: str, side: Side, order_type: OrderType, qty: int,
                limit_price: Decimal | None, validity: str = "GTC") -> str:
    if validity not in ("GTC", "DAY"):
        raise ValueError("validity must be GTC or DAY")
    oid = f"or_{uuid.uuid4().hex[:8]}"
    ts = now_ms()
    with _tx(conn):
        conn.execute(
            "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity,"
            " status, filled_qty, created_at_ms, updated_at_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?)",
            (oid, trade_id, side.value, order_type.value, qty,
             None if limit_price is None else str(limit_price), validity, ts, ts),
        )
        _audit(conn, "ORDER_PLACED", oid,
               f"trade={trade_id} side={side.value} type={order_type.value} qty={qty} "
               f"limit={limit_price} validity={validity}")
    return oid


def place_trigger_order(conn, trade_id: str, qty: int, limit_price: Decimal,
                        trigger_price: Decimal, validity: str = "GTC") -> str:
    """Store a BUY LIMIT trigger order. It waits (WAITING_TRIGGER) and reserves no cash.

    Rule (decided 23 Nov 2026): limit must be at or above the trigger. A limit below the trigger
    is refused, both here and in the UI.
    """
    if validity not in ("GTC", "DAY"):
        raise ValueError("validity must be GTC or DAY")
    if limit_price < trigger_price:
        raise ValueError("for a BUY trigger the limit must be at or above the trigger price")
    if trigger_price <= 0 or limit_price <= 0:
        raise ValueError("trigger and limit must be positive")
    oid = f"or_{uuid.uuid4().hex[:8]}"
    ts = now_ms()
    with _tx(conn):
        conn.execute(
            "INSERT INTO orders(id, trade_id, side, order_type, qty, limit_price, validity,"
            " status, filled_qty, created_at_ms, updated_at_ms, trigger_price)"
            " VALUES (?, ?, 'BUY', 'LIMIT', ?, ?, ?, 'WAITING_TRIGGER', 0, ?, ?, ?)",
            (oid, trade_id, qty, str(limit_price), validity, ts, ts, str(trigger_price)),
        )
        _audit(conn, "TRIGGER_PLACED", oid,
               f"trade={trade_id} qty={qty} limit={limit_price} trigger={trigger_price} "
               f"validity={validity}")
    return oid


def activate_triggers(conn, instrument_key: str, ltp: Decimal) -> list[str]:
    """Move WAITING_TRIGGER BUY orders to PENDING when LTP reaches the trigger (LTP >= trigger).

    Cash is checked at activation. If it no longer covers the order, the trigger is REJECTED
    with a reason, not left waiting. Idempotent: an activated order is no longer WAITING.
    Returns ids that became PENDING.
    """
    from app.store import ledger
    rows = conn.execute(
        "SELECT o.id, o.trade_id, o.qty, o.limit_price, o.trigger_price FROM orders o "
        "JOIN trades t ON t.id = o.trade_id "
        "WHERE t.instrument_key = ? AND o.status = 'WAITING_TRIGGER' "
        "AND o.side = 'BUY' AND o.order_type = 'LIMIT'", (instrument_key,)).fetchall()
    activated = []
    for r in rows:
        if ltp < Decimal(r["trigger_price"]):
            continue
        with _tx(conn):
            try:
                ledger.check_can_place(conn, r["trade_id"], Side.BUY, OrderType.LIMIT,
                                       r["qty"], Decimal(r["limit_price"]))
            except ledger.LedgerError as e:
                conn.execute("UPDATE orders SET status='REJECTED', reason=?, updated_at_ms=? "
                             "WHERE id=? AND status='WAITING_TRIGGER'",
                             (f"TRIGGER_CASH: {e}", now_ms(), r["id"]))
                _audit(conn, "TRIGGER_REJECTED", r["id"], f"ltp={ltp} {e}")
                continue
            conn.execute("UPDATE orders SET status='PENDING', updated_at_ms=? "
                         "WHERE id=? AND status='WAITING_TRIGGER'", (now_ms(), r["id"]))
            _audit(conn, "TRIGGER_ACTIVATED", r["id"], f"ltp={ltp} trigger={r['trigger_price']}")
        activated.append(r["id"])
    return activated


def apply_snapshot(conn, order_id: str, snapshot: DepthSnapshot) -> dict:
    """Match one order against one depth snapshot, atomically.

    Returns a summary dict. Idempotent: an already-processed (order, snapshot)
    pair changes nothing.
    """
    with _tx(conn):
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if order is None:
            raise KeyError(f"unknown order {order_id}")
        if order["status"] in ("FILLED", "CANCELLED", "EXPIRED", "REJECTED"):
            return {"status": order["status"], "fills": 0, "note": "order not active"}

        refusal = book_refusal(snapshot)
        if refusal is not None:
            # Invalid book: no fills, no status change, and the snapshot is NOT marked
            # processed, so a later valid snapshot can still be applied. Market orders
            # must not be cancelled on a refused book.
            log.warning("book refused reason=%s order=%s snapshot=%s exch_ts_ms=%s",
                        refusal, order_id, snapshot.snapshot_id, snapshot.exchange_ts_ms)
            return {"status": order["status"], "fills": 0, "note": refusal}

        seen = conn.execute(
            "SELECT 1 FROM processed_snapshots WHERE order_id = ? AND snapshot_id = ?",
            (order_id, snapshot.snapshot_id),
        ).fetchone()
        if seen:
            return {"status": order["status"], "fills": 0, "note": "duplicate snapshot"}

        remaining = order["qty"] - order["filled_qty"]
        side = Side(order["side"])
        otype = OrderType(order["order_type"])
        limit = Decimal(order["limit_price"]) if order["limit_price"] is not None else None

        result = match_order(side, otype, remaining, snapshot, limit)
        ts = now_ms()
        label = None
        if result.fills:
            # Symbol and portfolio for the push text, resolved once per snapshot.
            label = conn.execute(
                "SELECT COALESCE(i.symbol, t.instrument_key), p.name FROM trades t"
                " JOIN portfolios p ON p.id = t.portfolio_id"
                " LEFT JOIN instruments i ON i.instrument_key = t.instrument_key WHERE t.id = ?",
                (order["trade_id"],)).fetchone()
        for f in result.fills:
            cur = conn.execute(
                "INSERT INTO executions(order_id, trade_id, side, price, qty, snapshot_id,"
                " level_index, exchange_ts_ms, receive_ts_ms, created_at_ms)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (order_id, order["trade_id"], side.value, str(f.price), f.qty,
                 snapshot.snapshot_id, f.level_index, snapshot.exchange_ts_ms,
                 snapshot.receive_ts_ms, ts),
            )
            # The push is an outbox row inside this same transaction: it commits with the fill or not
            # at all, and the sender delivers it after the transaction closes.
            from app.push import outbox as push_outbox
            symbol = label[0] if label else order["trade_id"]
            portfolio = label[1] if label else ""
            push_outbox.emit(
                conn, "FILL", f"FILL:{cur.lastrowid}",
                f"{side.value} filled: {symbol} {f.qty} @ {f.price}",
                f"{portfolio} · {side.value.lower()} {f.qty} at {f.price}",
                {"route": "alerts", "trade_id": order["trade_id"]})

        new_filled = order["filled_qty"] + result.filled_qty
        # Market: unfilled remainder is cancelled after this pass (spec 5/6), EXCEPT a stop-loss sell:
        # a fired stop keeps retrying on later usable books until it fills or is cancelled.
        # Limit: remainder stays pending for later snapshots (GTC) or expires (DAY, handled elsewhere).
        is_stop = order["sl_kind"] is not None
        if new_filled == order["qty"]:
            status = "FILLED"
        elif otype is OrderType.MARKET and not is_stop:
            # Unfilled remainder of a market order is cancelled, not left pending.
            status = "CANCELLED"
        else:
            status = "PARTIALLY_FILLED" if new_filled > 0 else "PENDING"

        reason = result.reason
        if otype is OrderType.MARKET and status == "CANCELLED":
            reason = reason or "UNFILLED_REMAINDER_CANCELLED"

        conn.execute(
            "UPDATE orders SET status = ?, filled_qty = ?, reason = ?, updated_at_ms = ? WHERE id = ?",
            (status, new_filled, reason, ts, order_id),
        )
        conn.execute(
            "INSERT INTO processed_snapshots(order_id, snapshot_id, processed_at_ms) VALUES (?, ?, ?)",
            (order_id, snapshot.snapshot_id, ts),
        )
        _audit(conn, "SNAPSHOT_APPLIED", order_id,
               f"snapshot={snapshot.snapshot_id} fills={len(result.fills)} "
               f"qty={result.filled_qty} status={status} reason={reason}")
        if result.fills:
            sync_trade(conn, order["trade_id"])
            # Charges commit with the fill: cash can never reflect a fill without its charges.
            from app.store import charges as charge_store
            charge_store.record_for_trade(conn, order["trade_id"])
        if side is Side.BUY and result.filled_qty > 0:
            # First buy fill opens the position: a pending stop becomes a stop-loss sell now.
            # The fill price is passed in: a pending trailing stop is anchored to it.
            from app.store import sell_legs
            armed = sell_legs.convert_pending_stop(conn, order["trade_id"], result.fills[0].price)
            if armed is not None:
                _audit(conn, "STOP_ARMED_ON_FILL", armed, f"buy={order_id}")
            # Later fills of a partly filled entry: an auto-sized stop follows the shares held.
            sell_legs.grow_auto_stop(conn, order["trade_id"])
        return {"status": status, "fills": len(result.fills),
                "filled_qty": result.filled_qty, "avg_price": result.avg_price,
                "reason": reason}


def expire_day_orders(conn, cutoff_ms: int) -> list[str]:
    """Expire active DAY orders created before the cutoff. GTC orders are untouched.

    Idempotent: an order already EXPIRED is no longer active, so a second call
    changes nothing. Keeps any partial fills already recorded (status EXPIRED,
    filled_qty unchanged). Returns the expired order ids.
    """
    ts = now_ms()
    with _tx(conn):
        rows = conn.execute(
            "SELECT id FROM orders WHERE validity = 'DAY' "
            "AND status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED') AND created_at_ms < ?",
            (cutoff_ms,)).fetchall()
        ids = [r[0] for r in rows]
        for oid in ids:
            conn.execute(
                "UPDATE orders SET status = 'EXPIRED', reason = 'DAY_ORDER_CUTOFF', "
                "updated_at_ms = ? WHERE id = ?", (ts, oid))
            _audit(conn, "ORDER_EXPIRED", oid, f"validity=DAY cutoff_ms={cutoff_ms}")
        return ids


def cancel_order(conn, order_id: str, reason: str = "USER_CANCELLED") -> dict:
    """Cancel an active order. Fills already recorded are kept; only the remainder is cancelled.

    Waiting stop-loss sells (WAITING_TRIGGER) can be cancelled too. Raises KeyError if the order
    does not exist, ValueError if it is no longer active. The status check runs inside the
    transaction, so a snapshot that fills the order first makes this a clean refusal rather than
    a lost update.
    """
    with _tx(conn):
        row = conn.execute("SELECT status, qty, filled_qty FROM orders WHERE id = ?",
                           (order_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown order {order_id}")
        if row["status"] not in ("WAITING_TRIGGER", "PENDING", "PARTIALLY_FILLED"):
            raise ValueError(f"order is {row['status']}, not active")
        ts = now_ms()
        conn.execute("UPDATE orders SET status = 'CANCELLED', reason = ?, updated_at_ms = ? "
                     "WHERE id = ?", (reason, ts, order_id))
        _audit(conn, "ORDER_CANCELLED", order_id,
               f"reason={reason} filled={row['filled_qty']} of {row['qty']}")
    return {"order_id": order_id, "status": "CANCELLED", "filled_qty": row["filled_qty"],
            "reason": reason}


def modify_buy(conn, order_id: str, qty: int, limit_price: Decimal, *, trigger: Decimal | None,
               validity: str = "GTC") -> dict:
    """Edit an unfilled BUY: qty, limit, validity, and Limit <-> Trigger.

    trigger=None -> a plain LIMIT buy (PENDING, reserves cash). trigger set -> a trigger buy
    (WAITING_TRIGGER, reserves nothing until it activates). Only unfilled active buys can be
    edited. The cash check excludes this order's own reservation and runs in the same
    transaction as the write, so the check and the change are atomic.
    """
    from app.store import ledger
    if validity not in ("GTC", "DAY"):
        raise ValueError("validity must be GTC or DAY")
    if limit_price <= 0 or (trigger is not None and trigger <= 0):
        raise ValueError("limit and trigger must be positive")
    if trigger is not None and limit_price < trigger:
        raise ValueError("for a BUY trigger the limit must be at or above the trigger price")
    with _tx(conn):
        row = conn.execute("SELECT o.side, o.status, o.qty, o.filled_qty, o.limit_price, o.validity, "
                           "o.trigger_price, o.trade_id, o.sl_kind, t.portfolio_id FROM orders o "
                           "JOIN trades t ON t.id = o.trade_id WHERE o.id = ?",
                           (order_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown order {order_id}")
        if row["side"] != "BUY" or row["sl_kind"] is not None:
            raise ValueError("only a buy order can be edited here")
        if row["status"] not in ("PENDING", "WAITING_TRIGGER") or row["filled_qty"] != 0:
            raise ValueError(f"order is {row['status']} with {row['filled_qty']} filled; "
                             "only an unfilled buy can be edited")
        new_status = "WAITING_TRIGGER" if trigger is not None else "PENDING"
        if trigger is None:
            # Plain limit: it reserves cash now, so the check runs against free cash.
            need = limit_price * qty
            free = (ledger.portfolio_cash(conn, row["portfolio_id"])
                    - ledger.reserved_cash(conn, row["portfolio_id"], exclude_order=order_id))
            if need > free:
                raise ledger.LedgerError(f"insufficient free cash: need {need}, free {free}")
        ts = now_ms()
        conn.execute("UPDATE orders SET qty = ?, order_type = 'LIMIT', limit_price = ?, "
                     "trigger_price = ?, validity = ?, status = ?, updated_at_ms = ? WHERE id = ?",
                     (qty, str(limit_price), None if trigger is None else str(trigger),
                      validity, new_status, ts, order_id))
        _audit(conn, "ORDER_EDITED", order_id,
               f"qty {row['qty']}->{qty} limit {row['limit_price']}->{limit_price} "
               f"trigger {row['trigger_price']}->{trigger} validity {row['validity']}->{validity} "
               f"status {row['status']}->{new_status}")
    return {"order_id": order_id, "status": new_status, "qty": qty,
            "limit_price": str(limit_price), "trigger_price": None if trigger is None else str(trigger),
            "validity": validity}


def market_buy_cost(snapshot: DepthSnapshot, qty: int) -> tuple[Decimal, int]:
    """Cost and fillable quantity of a market buy walking the ask book, from one snapshot.

    Pure. Used for the cash check before the order is stored. Refuses a book that cannot
    match (crossed or one-sided) by returning zero fillable.
    """
    if book_refusal(snapshot) is not None:
        return Decimal(0), 0
    cost, left = Decimal(0), qty
    for lvl in snapshot.asks:
        if left == 0:
            break
        take = min(left, lvl.qty)
        cost += lvl.price * take
        left -= take
    return cost, qty - left


class _tx:
    """Explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK. Nested use is an error."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        if self.conn.in_transaction:
            raise RuntimeError("nested transaction")
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False


def place_checked_order(conn, trade_id: str, side: Side, order_type: OrderType, qty: int,
                        limit_price: Decimal | None, validity: str = "GTC",
                        best_ask: Decimal | None = None) -> str:
    """Place an order only if the ledger can cover it (cash for buys, free position for sells).

    Raises ledger.LedgerError and stores nothing when the check fails.
    """
    from app.store import ledger

    ledger.check_can_place(conn, trade_id, side, order_type, qty, limit_price, best_ask)
    return place_order(conn, trade_id, side, order_type, qty, limit_price, validity)
