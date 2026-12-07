"""Charge rows for paper fills: written with the fill, read by the ledger and the readouts.

One row per component per fill (see app/engine/charges.py for the rates and the delivery/intraday
rule). Append-only: a row is never updated or deleted, so portfolio cash minus the sum of rows is
reproducible from the events alone.

`record_for_trade` recomputes the whole trade from its executions and inserts what is missing, which
makes it idempotent: a retried fill, a duplicate call, or a backfill after a bug all converge on the
same rows. DP charges are kept to one per (portfolio, instrument, IST day), across trades.
"""

from __future__ import annotations

from decimal import Decimal

from app.engine import charges as engine

D0 = Decimal("0")


def executions(conn, trade_id: str):
    return conn.execute(
        "SELECT id, order_id, side, price, qty, created_at_ms FROM executions "
        "WHERE trade_id = ? ORDER BY id", (trade_id,)).fetchall()


def _trade_meta(conn, trade_id: str):
    row = conn.execute("SELECT portfolio_id, instrument_key FROM trades WHERE id = ?",
                       (trade_id,)).fetchone()
    if row is None:
        raise KeyError(f"unknown trade {trade_id}")
    return row[0], row[1]


def dp_paid(conn, portfolio_id: str, instrument_key: str, day: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM charges WHERE portfolio_id = ? AND instrument_key = ? AND kind = ? AND day = ?",
        (portfolio_id, instrument_key, engine.DP, day)).fetchone() is not None


def record_for_trade(conn, trade_id: str, created_at_ms: int | None = None) -> int:
    """Insert the charge rows this trade is missing. Returns how many rows were written.

    Call inside the fill's transaction: charges and the fill commit together, so cash can never
    reflect a fill without its charges.
    """
    portfolio_id, instrument_key = _trade_meta(conn, trade_id)
    rows = executions(conn, trade_id)
    if not rows:
        return 0
    # The DP line is read by a person: show the symbol, not NSE_EQ|INE...
    symbol = conn.execute("SELECT symbol FROM instruments WHERE instrument_key = ?",
                          (instrument_key,)).fetchone()
    events = engine.compute(rows, instrument_key=instrument_key,
                            instrument_label=symbol[0] if symbol else None)
    exec_ts = {e["id"]: int(e["created_at_ms"]) for e in rows}
    written = 0
    for ev in events:
        dp_key = ev.get("dp_key")
        if dp_key and dp_paid(conn, portfolio_id, dp_key[0], dp_key[1]):
            continue
        # Same instant as the execution that caused it, so the ledger shows a charge beside its fill.
        stamp = created_at_ms if created_at_ms is not None else exec_ts.get(ev["execution_id"], 0)
        cur = conn.execute(
            "INSERT OR IGNORE INTO charges(portfolio_id, trade_id, execution_id, order_id,"
            " instrument_key, kind, amount, basis, day, created_at_ms)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (portfolio_id, trade_id, ev["execution_id"], ev["order_id"], instrument_key,
             ev["kind"], str(ev["amount"]), ev["basis"], ev["day"], stamp),
        )
        written += max(cur.rowcount, 0)
    return written


def backfill(conn) -> int:
    """One-time: charge trades that filled before charges existed. Flagged in schema_meta.

    Runs on the connect path. Cash drops by these charges, which is the point: the account then
    reads as one that always paid them.
    """
    if conn.execute("SELECT 1 FROM schema_meta WHERE key = 'charges_backfilled_v1'").fetchone():
        return 0
    rows = conn.execute(
        "SELECT DISTINCT e.trade_id FROM executions e WHERE NOT EXISTS "
        "(SELECT 1 FROM charges c WHERE c.trade_id = e.trade_id)").fetchall()
    conn.execute("BEGIN IMMEDIATE")
    try:
        written = 0
        for (trade_id,) in rows:
            written += record_for_trade(conn, trade_id)
        conn.execute("INSERT INTO schema_meta(key, value) VALUES ('charges_backfilled_v1', ?)",
                     (str(written),))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return written


def trade_charges(conn, trade_id: str) -> Decimal:
    """Total charges charged to one trade, including charges on its buy legs."""
    total = D0
    for (amount,) in conn.execute("SELECT amount FROM charges WHERE trade_id = ?", (trade_id,)):
        total += Decimal(amount)
    return total


def by_trade(conn, portfolio_id: str) -> dict[str, Decimal]:
    """Charges per trade for one portfolio, in one query (no per-row lookups)."""
    out: dict[str, Decimal] = {}
    for trade_id, amount in conn.execute(
            "SELECT trade_id, amount FROM charges WHERE portfolio_id = ?", (portfolio_id,)):
        out[trade_id] = out.get(trade_id, D0) + Decimal(amount)
    return out


def total(conn, portfolio_id: str) -> Decimal:
    s = D0
    for (amount,) in conn.execute("SELECT amount FROM charges WHERE portfolio_id = ?",
                                  (portfolio_id,)):
        s += Decimal(amount)
    return s


def breakdown(conn, trade_id: str) -> list[dict]:
    """The rows of one trade, cheapest view for the detail screens."""
    return [dict(kind=r[0], amount=r[1], basis=r[2], day=r[3], execution_id=r[4])
            for r in conn.execute(
                "SELECT kind, amount, basis, day, execution_id FROM charges WHERE trade_id = ? "
                "ORDER BY id", (trade_id,))]
