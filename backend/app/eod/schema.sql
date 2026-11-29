-- EOD daily bars for the watchlist and held instruments. Prices as TEXT decimals.
CREATE TABLE IF NOT EXISTS eod_bars (
    instrument_key  TEXT NOT NULL,
    trade_date      TEXT NOT NULL,          -- YYYY-MM-DD (IST trading date)
    open            TEXT NOT NULL,
    high            TEXT NOT NULL,
    low             TEXT NOT NULL,
    close           TEXT NOT NULL,
    volume          INTEGER NOT NULL,
    source          TEXT NOT NULL,          -- e.g. 'upstox_historical_days'
    fetched_at_ms   INTEGER NOT NULL,
    raw_json        TEXT NOT NULL,          -- exact candle row as received
    PRIMARY KEY (instrument_key, trade_date)
);

CREATE TABLE IF NOT EXISTS eod_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date      TEXT NOT NULL,
    instrument_key  TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('SAVED', 'UNCHANGED', 'MISSING', 'INVALID', 'CONFLICT', 'ERROR')),
    detail          TEXT,
    ran_at_ms       INTEGER NOT NULL
);

-- Append-only: a CONFLICT is recorded, never overwritten.
CREATE TRIGGER IF NOT EXISTS eod_bars_no_update BEFORE UPDATE ON eod_bars
BEGIN
    SELECT RAISE(ABORT, 'eod_bars is append-only; conflicts go to eod_runs');
END;
