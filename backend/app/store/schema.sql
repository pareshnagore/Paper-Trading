-- Paper-trading operational store (SQLite). Money and prices are stored as TEXT
-- decimals; never binary floats. Timestamps are integer epoch milliseconds (UTC).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS portfolios (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    initial_capital TEXT NOT NULL,
    -- Cap on simultaneously used slots (open position, or a trade with a working buy). NULL = no cap.
    max_positions   INTEGER CHECK (max_positions IS NULL OR max_positions > 0),
    created_at_ms   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS instruments (
    instrument_key TEXT PRIMARY KEY,
    exchange       TEXT NOT NULL CHECK (exchange IN ('NSE', 'BSE')),
    symbol         TEXT NOT NULL,
    tick_size      TEXT NOT NULL,
    lot_size       INTEGER NOT NULL DEFAULT 1 CHECK (lot_size > 0)
);

-- A trade is one investment idea lifecycle in one instrument and portfolio.
-- open_qty, avg_cost and realized_gross are caches derived from executions.
CREATE TABLE IF NOT EXISTS trades (
    id              TEXT PRIMARY KEY,
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    instrument_key  TEXT NOT NULL REFERENCES instruments(instrument_key),
    setup           TEXT,
    thesis          TEXT,
    notes           TEXT,
    status          TEXT NOT NULL CHECK (status IN ('PENDING', 'OPEN', 'CLOSED')),
    open_qty        INTEGER NOT NULL DEFAULT 0 CHECK (open_qty >= 0),
    avg_cost        TEXT,
    realized_gross  TEXT NOT NULL DEFAULT '0',
    created_at_ms   INTEGER NOT NULL,
    closed_at_ms    INTEGER
);

CREATE TABLE IF NOT EXISTS orders (
    id              TEXT PRIMARY KEY,
    trade_id        TEXT NOT NULL REFERENCES trades(id),
    side            TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    order_type      TEXT NOT NULL CHECK (order_type IN ('MARKET', 'LIMIT')),
    qty             INTEGER NOT NULL CHECK (qty > 0),
    limit_price     TEXT,
    validity        TEXT NOT NULL CHECK (validity IN ('GTC', 'DAY')),
    status          TEXT NOT NULL CHECK (status IN
                        ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED', 'FILLED',
                         'CANCELLED', 'EXPIRED', 'REJECTED', 'REPLACED')),
    filled_qty      INTEGER NOT NULL DEFAULT 0 CHECK (filled_qty >= 0 AND filled_qty <= qty),
    reason          TEXT,
    created_at_ms   INTEGER NOT NULL,
    updated_at_ms   INTEGER NOT NULL,
    -- Trigger BUY: stored with trigger_price; no cash reserved until it activates (PENDING).
    trigger_price   TEXT,
    -- Stop-loss sell (SL): the trigger rule. NULL for every other order.
    -- INTRADAY_HARD = instant (LTP), CANDLE15_CLOSE = 15-min candle close, DAILY_CLOSE = EOD close,
    -- TRAILING_GAP = high-water mark of the LTP minus trail_gap, moving up only.
    sl_kind         TEXT CHECK (sl_kind IN ('INTRADAY_HARD', 'CANDLE15_CLOSE', 'DAILY_CLOSE',
                                            'TRAILING_GAP')),
    -- Next-session child of a DAILY_CLOSE SL (the limit/market that replaces the SL).
    parent_order_id TEXT,
    -- DAILY_CLOSE SL: the trade date whose official close breached the stop.
    breached_on     TEXT,
    -- SL that fired (now a market sell in progress). Set once.
    triggered_at_ms INTEGER,
    -- DAILY_CLOSE SL: trade date whose official close is still missing (alert, no substitute).
    eod_pending_date TEXT,
    -- Stop-loss sell sized to the filled quantity: follows later fills of the same entry. Cleared
    -- when the user sets or edits the quantity, so a deliberate partial stop is never resized.
    qty_follows_fill INTEGER NOT NULL DEFAULT 0,
    -- TRAILING_GAP: the gap in rupees per share, and the highest LTP seen since the stop was armed.
    -- trigger_price holds high-water mark - trail_gap, so every screen and the fired path read it
    -- like any other stop. Both are NULL for every other order.
    trail_gap       TEXT,
    hwm_price       TEXT,
    CHECK ((order_type = 'LIMIT') = (limit_price IS NOT NULL)),
    CHECK (trigger_price IS NULL OR (side = 'BUY' AND order_type = 'LIMIT' AND sl_kind IS NULL)
                                 OR (side = 'SELL' AND order_type = 'MARKET' AND sl_kind IS NOT NULL)),
    CHECK (sl_kind IS NULL OR (side = 'SELL' AND order_type = 'MARKET' AND trigger_price IS NOT NULL)),
    CHECK ((sl_kind = 'TRAILING_GAP') = (trail_gap IS NOT NULL))
);

-- Protection requested before the entry fills. Not an order: it becomes an SL order when the
-- position opens (sized to the position then). One per trade. The one-active-SL-per-trade index
-- lives in store._ensure_sl_index: it cannot be created here, because on an existing database
-- this file runs before the column exists.
-- A pending trailing stop carries a gap instead of a price: its trigger is the arming fill's
-- price minus the gap, so a fill better than the limit can never place it above the market.
CREATE TABLE IF NOT EXISTS pending_stops (
    trade_id        TEXT PRIMARY KEY REFERENCES trades(id),
    sl_kind         TEXT NOT NULL CHECK (sl_kind IN ('INTRADAY_HARD', 'CANDLE15_CLOSE',
                                                     'DAILY_CLOSE', 'TRAILING_GAP')),
    trigger_price   TEXT,
    planned_entry   TEXT,
    created_at_ms   INTEGER NOT NULL,
    trail_gap       TEXT,
    CHECK (sl_kind <> 'TRAILING_GAP' OR trail_gap IS NOT NULL),
    CHECK (sl_kind = 'TRAILING_GAP' OR trigger_price IS NOT NULL)
);

-- Append-only simulated fills. One row per depth level consumed.
CREATE TABLE IF NOT EXISTS executions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id        TEXT NOT NULL REFERENCES orders(id),
    trade_id        TEXT NOT NULL REFERENCES trades(id),
    side            TEXT NOT NULL CHECK (side IN ('BUY', 'SELL')),
    price           TEXT NOT NULL,
    qty             INTEGER NOT NULL CHECK (qty > 0),
    snapshot_id     TEXT NOT NULL,
    level_index     INTEGER NOT NULL CHECK (level_index >= 0),
    exchange_ts_ms  INTEGER NOT NULL,
    receive_ts_ms   INTEGER NOT NULL,
    created_at_ms   INTEGER NOT NULL,
    UNIQUE (order_id, snapshot_id, level_index)
);

-- Idempotency: a given depth snapshot is consumed at most once per order.
CREATE TABLE IF NOT EXISTS processed_snapshots (
    order_id        TEXT NOT NULL REFERENCES orders(id),
    snapshot_id     TEXT NOT NULL,
    processed_at_ms INTEGER NOT NULL,
    PRIMARY KEY (order_id, snapshot_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_ms       INTEGER NOT NULL,
    event       TEXT NOT NULL,
    entity_id   TEXT,
    detail      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_trade   ON orders(trade_id);
CREATE INDEX IF NOT EXISTS idx_orders_status  ON orders(status);
CREATE INDEX IF NOT EXISTS idx_exec_order     ON executions(order_id);
CREATE INDEX IF NOT EXISTS idx_exec_trade     ON executions(trade_id);

CREATE TRIGGER IF NOT EXISTS executions_no_update BEFORE UPDATE ON executions
BEGIN
    SELECT RAISE(ABORT, 'executions are append-only');
END;

CREATE TRIGGER IF NOT EXISTS executions_no_delete BEFORE DELETE ON executions
BEGIN
    SELECT RAISE(ABORT, 'executions are append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

INSERT OR IGNORE INTO schema_meta(key, value) VALUES ('schema_version', '1');

-- Stop rules. One ACTIVE rule per trade at a time. Changes are new versions; rows are never edited.
CREATE TABLE IF NOT EXISTS stop_rules (
    id              TEXT PRIMARY KEY,
    trade_id        TEXT NOT NULL REFERENCES trades(id),
    version         INTEGER NOT NULL CHECK (version >= 1),
    kind            TEXT NOT NULL CHECK (kind IN ('INTRADAY_HARD', 'DAILY_CLOSE', 'CANDLE15_CLOSE')),
    stop_price      TEXT NOT NULL,
    superseded_by   TEXT,                       -- id of the newer version; NULL = current
    created_at_ms   INTEGER NOT NULL,
    UNIQUE (trade_id, version)
);

-- Stop evaluations: the trigger decision, kept separate from any simulated exit.
CREATE TABLE IF NOT EXISTS stop_triggers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stop_rule_id    TEXT NOT NULL REFERENCES stop_rules(id),
    trade_id        TEXT NOT NULL REFERENCES trades(id),
    status          TEXT NOT NULL CHECK (status IN
                        ('TRIGGERED', 'PENDING_EOD_CONFIRMATION', 'EXIT_SCHEDULED', 'EXIT_DONE', 'NOT_TRIGGERED')),
    trigger_price   TEXT,                       -- LTP or official close that was compared
    trigger_source  TEXT NOT NULL,              -- e.g. 'LTP', 'EOD_CLOSE'
    trigger_ts_ms   INTEGER NOT NULL,
    detail          TEXT,
    created_at_ms   INTEGER NOT NULL
);

CREATE TRIGGER IF NOT EXISTS stop_rules_no_update BEFORE UPDATE OF kind, stop_price, version, trade_id ON stop_rules
BEGIN
    SELECT RAISE(ABORT, 'stop_rules are versioned; insert a new version instead');
END;

CREATE TRIGGER IF NOT EXISTS stop_triggers_no_update BEFORE UPDATE ON stop_triggers
BEGIN
    SELECT RAISE(ABORT, 'stop_triggers are append-only');
END;

-- App watchlists: named lists of instruments (Momentum, Value, Swing). Symbols only; no tokens.
CREATE TABLE IF NOT EXISTS watchlists (
    name            TEXT PRIMARY KEY,
    created_at_ms   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS watchlist_items (
    watchlist_name  TEXT NOT NULL REFERENCES watchlists(name),
    instrument_key  TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    added_at_ms     INTEGER NOT NULL,
    position        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (watchlist_name, instrument_key)
);

-- Charges are append-only events: one row per component per fill. Portfolio cash subtracts the
-- sum for the portfolio, so cash and P&L are net of what a real broker would charge.
-- STT on delivery buys and stamp duty depend on how long shares are held, so they are charged on
-- the sell that consumes them (see app/engine/charges.py); rows are never revised or refunded.
CREATE TABLE IF NOT EXISTS charges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio_id    TEXT NOT NULL REFERENCES portfolios(id),
    trade_id        TEXT NOT NULL REFERENCES trades(id),
    execution_id    INTEGER REFERENCES executions(id),
    order_id        TEXT,
    instrument_key  TEXT,
    kind            TEXT NOT NULL,
    amount          TEXT NOT NULL,
    basis           TEXT,
    day             TEXT NOT NULL,
    created_at_ms   INTEGER NOT NULL,
    UNIQUE (execution_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_charges_portfolio ON charges(portfolio_id, day);
CREATE INDEX IF NOT EXISTS idx_charges_trade ON charges(trade_id);

-- Push notification plumbing. Tokens are registered by the app; events are an outbox so a push is
-- written in the same transaction as the state change that caused it and sent by a background
-- sender. dedupe_key is UNIQUE: one push per event, ever (the owner chose no repeats).
CREATE TABLE IF NOT EXISTS push_tokens (
    token          TEXT PRIMARY KEY,
    platform       TEXT NOT NULL DEFAULT 'android',
    created_at_ms  INTEGER NOT NULL,
    last_seen_ms   INTEGER NOT NULL,
    dead           INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS push_events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL,
    dedupe_key     TEXT NOT NULL UNIQUE,
    title          TEXT NOT NULL,
    body           TEXT NOT NULL,
    data_json      TEXT,
    created_at_ms  INTEGER NOT NULL,
    sent_at_ms     INTEGER,
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT
);

CREATE INDEX IF NOT EXISTS idx_push_events_unsent ON push_events(sent_at_ms);
