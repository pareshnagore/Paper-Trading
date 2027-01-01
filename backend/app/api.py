"""FastAPI layer for the paper-trading backend (v1).

Long-only cash equities, three portfolios (Momentum, Value, Swing), gross figures.
Token policy: the Upstox token is held in process memory only and is never logged. Two
sources feed it. On the PC it is sent per session via POST /session/token. On the VM,
setting LEAP_TOKEN_FILE makes the backend read algo's token file itself, so a daily approval
needs no paste. The backend never writes the token to disk. Restarting clears it; on the VM it
is read again from the file.

Orders are matched only against a depth snapshot supplied through the feed boundary
(POST /snapshots/{instrument_key}). The API does not fetch market data by itself yet.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Iterator, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.engine.matching import DepthSnapshot, Level, OrderType, Side
from app.feed.freshness import FEED_MAX_AGE_MS, FEED_STALE, feed_is_stale
from app.feed.marks import MarkBook
from app.feed import prices as price_service
from app.feed.recorder import FrameRecorder, prune_recordings
from app.feed.token_source import read_token_file
from app.feed import upstox_candles
from app.feed import upstox_rest
from app.feed.runner import FeedRunner
from app.engine import risk as risk_engine
from app.engine import next_session_loop
from app.engine import stops as sp
from app.engine.stop_wiring import StopWiring
from app.store import sell_legs
from app.eod.scheduler import EodScheduler
from app.push.reminders import ReminderScheduler
from app.store import charges as charge_store
from app.store import cutoff
from app.store import ledger
from app.store import store as st
from app.push import fcm
from app.push import outbox as push_outbox
from app.push import watcher as push_watcher

D = Decimal
D0 = Decimal("0")

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "paper.db"
EOD_DB = Path(__file__).resolve().parents[2] / "data" / "eod.db"
PORTFOLIOS = ("Momentum", "Value", "Swing", "Volume")
# Slot caps per portfolio. Volume is a scan list: five ideas at a time, five lakhs, no more.
MAX_POSITIONS = {"Volume": 5}
CAPITAL = Decimal("500000")  # Rs 5,00,000 each (confirmed)
log = logging.getLogger("api")


class _State:
    db_path: Path = DEFAULT_DB
    token: str | None = None          # in memory only; never persisted
    lock = threading.Lock()
    runner = None                     # FeedRunner, started on token
    wiring = None                     # StopWiring, shared with the runner
    marks = None                      # MarkBook: last traded price per instrument (fresh only)
    eod = None                        # EodScheduler, created in api.configure_eod()
    recorder = None                    # FrameRecorder for the current feed run (data/recordings)


WATCHLIST = Path(__file__).resolve().parents[2] / "config" / "watchlist.txt"


def _watchlist_keys() -> list[str]:
    """Keys the feed must subscribe: config/watchlist.txt, every symbol on the app's watchlists,
    and every instrument with an active order. Without the last two, a placed order never
    gets quotes and can never fill (the 23 Nov INDHOTEL/ABFRL gap)."""
    keys: list[str] = []
    for line in WATCHLIST.read_text(encoding="utf-8").splitlines():
        key = line.split("#", 1)[0].strip()
        if key:
            keys.append(key)
    try:
        c = st.connect(_State.db_path)
        try:
            for (k,) in c.execute("SELECT DISTINCT instrument_key FROM watchlist_items"):
                keys.append(k)
            for (k,) in c.execute(
                    "SELECT DISTINCT t.instrument_key FROM orders o JOIN trades t ON t.id = o.trade_id "
                    "WHERE o.status IN ('WAITING_TRIGGER', 'PENDING', 'PARTIALLY_FILLED')"):
                keys.append(k)
            for (k,) in c.execute(
                    "SELECT DISTINCT t.instrument_key FROM pending_stops p JOIN trades t ON t.id = p.trade_id"):
                keys.append(k)
            # Held shares stay subscribed even after the symbol leaves a watchlist, so the position
            # keeps its mark (and its portfolio keeps its value) across a backend restart.
            for (k,) in c.execute(
                    "SELECT DISTINCT t.instrument_key FROM trades t WHERE "
                    " (SELECT COALESCE(SUM(CASE WHEN e.side='BUY' THEN e.qty ELSE -e.qty END), 0) "
                    "  FROM executions e WHERE e.trade_id = t.id) > 0"):
                keys.append(k)
        finally:
            c.close()
    except sqlite3.Error:
        pass  # config list still subscribed if the store is unavailable at startup
    return sorted(set(keys))



class FeedHealth:
    """Last-frame time reported by the feed worker. None until a frame has arrived."""
    last_frame_ms: int | None = None


RECORDINGS_DIR = Path(__file__).resolve().parents[2] / "data" / "recordings"
# Cap on the whole recordings folder. Oldest files are deleted first when a new feed starts.
# One full trading day is about 180 MB, so 3 GB keeps roughly two to three weeks.
RECORDINGS_MAX_BYTES = int(float(os.environ.get("LEAP_RECORDINGS_MAX_GB", "3")) * 1024**3)


def _recording_path() -> Path:
    """One file per feed start, UTC stamp in the name (same convention as the existing files)."""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return RECORDINGS_DIR / f"{stamp}.jsonl"


def _close_recorder() -> None:
    rec = _State.recorder
    if rec is not None:
        rec.close()
        _State.recorder = None


def _last_price(c, trade_id: str) -> Decimal | None:
    """Last traded price for the trade's instrument from the live book, or None if there is none.

    Used by every path that sets a stop price: a stop at or above this would fire at once.
    """
    book = _State.marks
    if book is None:
        return None
    row = c.execute("SELECT instrument_key FROM trades WHERE id = ?", (trade_id,)).fetchone()
    if row is None:
        return None
    return book.get(row[0], int(time.time() * 1000))


def _conn() -> sqlite3.Connection:
    c = st.connect(_State.db_path)
    return c


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    """One connection for the duration of a request, closed however the handler exits."""
    c = _conn()
    try:
        yield c
    finally:
        c.close()


def init_portfolios(db_path: Path | None = None) -> None:
    """Create the portfolios if missing. Idempotent. A cap is set only on creation."""
    if db_path is not None:
        _State.db_path = db_path
    with _db() as c:
        for name in PORTFOLIOS:
            exists = c.execute("SELECT 1 FROM portfolios WHERE name=?", (name,)).fetchone()
            if not exists:
                st.create_portfolio(c, name, CAPITAL, max_positions=MAX_POSITIONS.get(name))


TOKEN_POLL_S = 60.0


async def _watch_token_file(path: Path, stop: asyncio.Event) -> None:
    """Poll algo's token file. Start the feed when a valid new token appears.

    Runs only when LEAP_TOKEN_FILE is set. The sync call never raises for a bad file,
    so a half-written or missing file is just "none" until the next poll.
    """
    while not stop.is_set():
        try:
            await asyncio.to_thread(sync_token_from_file, path)
        except Exception:  # noqa: BLE001 - keep polling; log the type, never the token
            print(f"token watcher: sync failed ({type(sys.exc_info()[1]).__name__})")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TOKEN_POLL_S)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    init_portfolios()
    _State.eod = EodScheduler(_State.db_path, EOD_DB, _watchlist_keys, lambda: _State.token)
    # the instrument list is resolved per run, so a symbol added mid-session is collected
    # 15:30 cutoff: startup sweep for the last cutoff, then one sweep per session close.
    stop = asyncio.Event()
    task = asyncio.create_task(cutoff.run_forever(_State.db_path, stop))
    # 16:30 EOD collection + daily-close stop evaluation (token from memory; skipped if unset).
    eod_task = asyncio.create_task(_State.eod.run_forever(stop))
    # Next-session exits: place the scheduled sell at the open, convert stale limits at +15 min.
    next_task = asyncio.create_task(next_session_loop.run_forever(_State.db_path, stop))
    # 15:20 reminder on every trading day: check the volume scan before the close.
    reminder = ReminderScheduler(_State.db_path)
    reminder_task = asyncio.create_task(reminder.run_forever(stop))
    # Token from algo's file (VM only): LEAP_TOKEN_FILE set means "read the token from this file".
    token_task = None
    token_file = os.environ.get("LEAP_TOKEN_FILE")
    if token_file:
        token_task = asyncio.create_task(_watch_token_file(Path(token_file), stop))
    # Push notifications: the sender drains the outbox and the watcher turns conditions into events.
    # Both run only when a Firebase project is configured, so tests and local runs never touch FCM.
    push_threads = []
    if fcm.enabled():
        sender = push_outbox.Sender(lambda: st.connect(_State.db_path))
        watcher = push_watcher.Watcher(
            lambda: st.connect(_State.db_path),
            failures_getter=lambda: [dict(v) for v in _match_failures.values()])
        sender.start()
        watcher.start()
        push_threads = [sender, watcher]
    try:
        yield
    finally:
        for t in push_threads:
            t.stop()
        stop.set()
        await task
        await eod_task
        await next_task
        await reminder_task
        if token_task is not None:
            await token_task


app = FastAPI(title="Paper trading v1", version="0.1", lifespan=_lifespan)


# ---------- models ----------

class TokenIn(BaseModel):
    token: str = Field(min_length=20)


class TradeIn(BaseModel):
    portfolio: str
    instrument_key: str
    symbol: str
    tick_size: str = "0.05"
    thesis: str | None = None


class StopIn(BaseModel):
    kind: Literal["INTRADAY_HARD", "DAILY_CLOSE", "CANDLE15_CLOSE", "TRAILING_GAP"]
    # TRAILING_GAP takes a gap instead of a price: the trigger is derived from the live price.
    stop_price: str | None = None
    trail_gap: str | None = None
    # Needed only when the trade has no open position yet (protection before the entry fills).
    # For a LIMIT buy it defaults to the limit price.
    planned_entry: str | None = None
    # Stop-loss quantity. Default: the free shares. Must not exceed them.
    qty: int | None = Field(default=None, gt=0)


class OrderIn(BaseModel):
    trade_id: str
    side: Side
    order_type: OrderType
    qty: int = Field(gt=0)
    limit_price: str | None = None
    validity: str = "GTC"
    # Optional protection, BUY orders only. Validated before the order is stored; it becomes a
    # stop-loss sell once the buy fills (kept as a pending stop until then).
    stop: StopIn | None = None


class DepthIn(BaseModel):
    snapshot_id: str
    exchange_ts_ms: int
    receive_ts_ms: int
    bids: list[tuple[str, int]]   # [(price, qty)] high -> low
    asks: list[tuple[str, int]]   # [(price, qty)] low -> high


def _dec(s: str | None, field: str) -> Decimal | None:
    if s is None:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        raise HTTPException(400, f"{field} is not a decimal: {s}")


# ---------- endpoints ----------

@app.post("/session/token")
def set_token(body: TokenIn) -> dict:
    _apply_token(body.token)
    return {"status": "set", "held_in_memory_only": True, "feed_runner": "running"}


def _apply_token(token: str) -> None:
    """Make `token` the active token and (re)start the feed runner with it.

    Shared by the phone's POST /session/token and the token-file watcher. The token is held
    in memory and handed to the runner; it is never logged or written to disk here.
    """
    with _State.lock:
        _State.token = token
    with _State.lock:
        if _State.runner is not None:
            _State.runner.stop()
            _State.runner = None
        _forget_book()  # a book from the previous run must not fill anything
        _close_recorder()
        wiring = StopWiring(_State.db_path)
        _State.wiring = wiring
        _State.marks = MarkBook()
        new_path = _recording_path()
        prune_recordings(RECORDINGS_DIR, RECORDINGS_MAX_BYTES, keep=new_path)
        _State.recorder = FrameRecorder(new_path)
        _State.runner = FeedRunner(token, _watchlist_keys(), match_instrument, FeedHealth,
                                   on_quote_hook=wiring.on_quote,
                                   on_gap_hook=lambda key: (_forget_book(key), wiring.on_feed_gap(key)),
                                   trigger_hook=_activate_triggers,
                                   marks=_State.marks, recorder=_State.recorder)
        _State.runner.start()


def sync_token_from_file(path: Path, now_ms: int | None = None) -> str:
    """Apply the token from algo's file when it is new and valid.

    Returns "applied" (a new token was started), "unchanged" (same token as before), or
    "none" (no valid token in the file). Never raises for a bad file.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    token = read_token_file(path, now)
    if token is None:
        return "none"
    if token == _State.token:
        return "unchanged"
    _apply_token(token)
    return "applied"


@app.get("/session/status")
def session_status() -> dict:
    return {"token_set": _State.token is not None}


@app.get("/portfolios")
def list_portfolios() -> list[dict]:
    with _db() as c:
        out = []
        for pid, name, cap, mx in c.execute(
                "SELECT id, name, initial_capital, max_positions FROM portfolios ORDER BY name"):
            cash = ledger.portfolio_cash(c, pid)
            out.append({"id": pid, "name": name, "initial_capital": cap,
                        "cash": str(cash), "reserved_cash": str(ledger.reserved_cash(c, pid)),
                        "charges": str(charge_store.total(c, pid)),
                        "max_positions": mx})
        return out


def _rest_quotes(keys: list[str], *, strict: bool = False) -> dict:
    """REST quotes for keys, keyed by instrument. With strict=False a failure gives {} so the
    price service can still use the feed. strict=True re-raises, so a rejected token reaches the
    caller as an error instead of blank prices."""
    tok = _State.token
    if tok is None or not keys:
        return {}
    try:
        return upstox_rest.quotes(tok, keys)
    except upstox_rest.UpstoxError as e:
        if strict and e.status in (401, 403):
            raise HTTPException(e.status, e.reason)
        return {}


def _prices_for_keys(keys: list[str], rest: dict | None = None) -> dict:
    """Shared price rule for Watchlist and Positions: {instrument_key: Price | None}."""
    now = int(time.time() * 1000)
    book = _State.marks
    feed = {}
    if book is not None:
        for k in keys:
            fm = book.latest(k)
            if fm is not None:
                feed[k] = fm
    # REST only for keys that have no live feed price: the feed is the first choice.
    need_rest = [k for k in keys if feed.get(k) is None or now - feed[k][1] > price_service.LIVE_WINDOW_MS]
    if rest is None:
        rest = _rest_quotes(need_rest)
    out = {}
    for k in keys:
        rq = rest.get(k)
        out[k] = price_service.resolve(now, feed.get(k), rq)
    return out


def _marks_for(conn, portfolio_id: str) -> dict:
    """Price used to value each open instrument in this portfolio (missing -> omitted)."""
    keys = [r[0] for r in conn.execute(
        "SELECT DISTINCT t.instrument_key FROM trades t WHERE t.portfolio_id = ?", (portfolio_id,))]
    out = {}
    for k, p in _prices_for_keys(keys).items():
        if p is not None:
            out[k] = p.price
    return out


@app.get("/portfolios/{portfolio_id}/summary")
def portfolio_summary(portfolio_id: str) -> dict:
    """Capital in use, total capital, return and ROI, and position count for one portfolio.

    Return is net: `total_pnl_net` is equity minus the opening capital, so every charge the broker
    took is already out of it. It needs a fresh mark for every open position; if one is missing,
    return and ROI are null, never valued at cost. `charges_pending` is what the open positions
    will still pay on their exit (STT and stamp duty are charged when the shares are sold).
    """
    with _db() as c:
        row = c.execute("SELECT name, initial_capital FROM portfolios WHERE id = ?",
                        (portfolio_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "unknown portfolio")
        initial = Decimal(row[1])
        r = risk_engine.portfolio_readout(c, portfolio_id, _marks_for(c, portfolio_id))
        cost_basis = Decimal(0)
        for p in r["positions"]:
            qty = p["qty"]
            avg = Decimal(p["avg_cost"]) if p["avg_cost"] is not None else None
            if avg is not None:
                cost_basis += avg * qty
        cash = Decimal(r["cash"])
        equity = Decimal(r["equity"])
        unvalued = bool(r["unvalued_trades"])
        realised_gross = Decimal(r["realised_gross"])
        realised_net = Decimal(r["realised_net"])
        market_value = equity - cash
        # Net is the account's own arithmetic: what is left, less what was put in.
        total_net = equity - initial
        total_gross = realised_gross + (market_value - cost_basis)
        roi = None if unvalued or initial == 0 else (total_net / initial * 100)
        return {
            "portfolio_id": portfolio_id,
            "name": row[0],
            "initial_capital": str(initial),
            "cash": str(cash),
            "used_capital": str(cost_basis),
            "equity": str(equity),
            "positions": len(r["positions"]),
            "charges_total": r["charges_total"],
            "charges_pending": r["charges_pending"],
            "realised_net": str(realised_net),
            "realised_gross": str(realised_gross),
            "unrealised_net": None if unvalued else str(total_net - realised_net),
            "total_pnl_net": None if unvalued else str(total_net),
            "total_pnl_gross": None if unvalued else str(total_gross),
            "roi_pct": None if roi is None else str(roi.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "unvalued": unvalued,
            "basis": "net of Upstox charges",
        }


@app.get("/portfolios/{portfolio_id}/readout")
def portfolio_readout_endpoint(portfolio_id: str) -> dict:
    """Cash, equity, open risk and positions. Marks are live LTPs; stale/missing -> unvalued."""
    with _db() as c:
        exists = c.execute("SELECT 1 FROM portfolios WHERE id = ?", (portfolio_id,)).fetchone()
        if exists is None:
            raise HTTPException(404, "unknown portfolio")
        out = risk_engine.portfolio_readout(c, portfolio_id, _marks_for(c, portfolio_id))
        out["mark_basis"] = "last traded price (current-session quote, fresh only)"
        return out


def _subscribe_live(key: str) -> None:
    """Subscribe one instrument on the running feed, so a mid-session add gets ticks at once.
    Best effort: with no feed running, the key is picked up at the next feed start."""
    runner = _State.runner
    if runner is not None and key:
        try:
            runner.add_keys([key])
        except Exception:  # noqa: BLE001 - a subscribe failure must not fail the add
            pass


def positions_used(conn, portfolio_id: str) -> int:
    """Slots in use: a trade holding shares, or one with a working buy and no fill yet.

    A trade that was created and abandoned (no fills, no working order) does not count, and a
    fully exited trade frees its slot. Buying more of an existing trade never adds a slot.
    """
    return risk_engine.positions_used(conn, portfolio_id)


@app.post("/trades")
def create_trade(body: TradeIn) -> dict:
    with _db() as c:
        row = c.execute("SELECT id, max_positions FROM portfolios WHERE name=?",
                        (body.portfolio,)).fetchone()
        if row is None:
            raise HTTPException(404, f"unknown portfolio {body.portfolio}")
        if row["max_positions"] is not None:
            used = positions_used(c, row["id"])
            if used >= row["max_positions"]:
                raise HTTPException(409, f"{body.portfolio} already has {used} of "
                                         f"{row['max_positions']} positions open")
        st.register_instrument(c, body.instrument_key, "NSE", body.symbol,
                               _dec(body.tick_size, "tick_size"))
        tid = st.create_trade(c, row["id"], body.instrument_key, thesis=body.thesis)
        _subscribe_live(body.instrument_key)
        return {"trade_id": tid}


@app.get("/trades/{trade_id}")
def get_trade(trade_id: str) -> dict:
    with _db() as c:
        t = c.execute("SELECT id, portfolio_id, instrument_key, status FROM trades WHERE id=?",
                      (trade_id,)).fetchone()
        if t is None:
            raise HTTPException(404, "unknown trade")
        qty, avg = ledger.position(c, trade_id)
        charges = charge_store.trade_charges(c, trade_id)
        gross_row = c.execute("SELECT realized_gross FROM trades WHERE id=?", (trade_id,)).fetchone()
        gross = Decimal(gross_row[0]) if gross_row is not None and gross_row[0] is not None else D0
        return {"trade_id": t[0], "portfolio_id": t[1], "instrument_key": t[2],
                "status": t[3], "open_qty": qty,
                "avg_cost": None if avg is None else str(avg),
                "reserved_sell_qty": ledger.reserved_qty(c, trade_id),
                "realised_gross": str(gross),
                "charges": str(charges),
                "realised_net": str((gross - charges).quantize(D("0.01"), rounding=ROUND_HALF_UP)),
                "stop": sell_legs.current_stop(c, trade_id)}


def _market_buy(c, body: "OrderIn", limit) -> dict:
    """MARKET buy: match once against the last fresh ask book, then cancel any unfilled remainder.

    Refused (nothing stored) when the feed is stale, there is no usable book, or free cash
    cannot cover the fills the book would give. The cash check, the order insert and the match
    run under one lock, so two buys cannot spend the same cash. Protection (stop) is set after
    the fill, as for limit buys.
    """
    if body.stop is not None:
        raise HTTPException(422, "protect a market buy after it fills: POST /trades/{id}/stops")
    now = int(time.time() * 1000)
    if feed_is_stale(FeedHealth.last_frame_ms, now):
        raise HTTPException(409, f"{FEED_STALE}: feed is stale; no market buy without a live book")
    key = c.execute("SELECT instrument_key FROM trades WHERE id = ?", (body.trade_id,)).fetchone()
    if key is None:
        raise HTTPException(404, "unknown trade")
    with _last_book_lock:
        snap = _last_book.get(key[0])
    if snap is None:
        raise HTTPException(409, "no usable order book for this instrument; market buy refused")
    cost, fillable = st.market_buy_cost(snap, body.qty)
    if fillable == 0:
        raise HTTPException(409, "book has no ask depth; market buy refused")
    with _market_lock:
        try:
            ledger.check_market_buy(c, body.trade_id, cost)
        except ledger.LedgerError as e:
            raise HTTPException(422, str(e))
        oid = st.place_order(c, body.trade_id, Side.BUY, OrderType.MARKET, body.qty, None,
                             body.validity)
        applied = st.apply_snapshot(c, oid, snap)
        if applied.get("status") not in ("FILLED", "CANCELLED"):
            # Market order left in a non-final state (should not happen): cancel the remainder.
            st.cancel_order(c, oid, reason="MARKET_BUY_REMAINDER")
            applied["status"] = "CANCELLED"
    filled = applied.get("filled_qty", 0)
    return {"order_id": oid, "status": applied["status"], "filled_qty": filled,
            "avg_price": None if applied.get("avg_price") is None else str(applied["avg_price"]),
            "requested_qty": body.qty, "reason": applied.get("reason")}


@app.post("/orders")
def place(body: OrderIn) -> dict:
    """Place a LIMIT buy, a LIMIT sell, or a MARKET sell.

    Buys: market buys are not offered yet (no reference ask). With `stop`, the protection is
    validated first. It is kept as a pending stop until the buy fills, then becomes a stop-loss sell.
    If the protection is refused, the buy is never stored.
    Sells: the free shares must cover the quantity (sells already placed are never changed).
    """
    with _db() as c:
        limit = _dec(body.limit_price, "limit_price")
        if body.side is Side.BUY and body.order_type is OrderType.MARKET:
            return _market_buy(c, body, limit)
        if body.order_type is OrderType.LIMIT and limit is None:
            raise HTTPException(422, "limit_price is required for a LIMIT order")
        if body.side is Side.SELL and body.stop is not None:
            raise HTTPException(422, "a stop-loss is placed with its own request (POST /trades/{id}/stops)")
        stop_price = planned = gap = None
        if body.stop is not None:
            stop_price = _dec(body.stop.stop_price, "stop_price")
            gap = _dec(body.stop.trail_gap, "trail_gap")
            planned = limit if body.order_type is OrderType.LIMIT else _dec(
                body.stop.planned_entry, "planned_entry")
            try:
                sell_legs.validate(c, body.trade_id, body.stop.kind, stop_price, planned,
                                   last_price=_last_price(c, body.trade_id), gap=gap)
            except sp.StopError as e:
                raise HTTPException(422, str(e))
        try:
            ledger.check_can_place(c, body.trade_id, body.side, body.order_type, body.qty, limit)
            oid = st.place_order(c, body.trade_id, body.side, body.order_type,
                                 body.qty, limit, body.validity)
        except ledger.LedgerError as e:
            raise HTTPException(422, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))
        except sqlite3.IntegrityError as e:
            raise HTTPException(400, f"rejected by store: {e}")
        if body.stop is not None:
            try:
                prot = sell_legs.set_stop(c, body.trade_id, body.stop.kind, stop_price, planned,
                                          gap=gap,
                                          # A trailing stop on a trade that already holds shares
                                          # anchors to the live price; before the first fill it is
                                          # anchored to the arming fill instead.
                                          last_price=(_last_price(c, body.trade_id)
                                                      if body.stop.kind == sp.TRAILING else None))
            except sp.StopError as e:
                st.cancel_order(c, oid)  # never leave an unprotected entry behind
                raise HTTPException(422, f"order cancelled, stop rejected: {e}")
            return {"order_id": oid, "status": "PENDING", "protection": prot}
        return {"order_id": oid, "status": "PENDING"}



@app.post("/orders/{order_id}/cancel")
def cancel(order_id: str) -> dict:
    """Cancel the unfilled remainder of an active order. Fills already recorded are kept."""
    with _db() as c:
        try:
            return st.cancel_order(c, order_id)
        except KeyError:
            raise HTTPException(404, "unknown order")
        except ValueError as e:
            raise HTTPException(409, str(e))


@app.post("/trades/{trade_id}/exit-all")
def exit_all_now(trade_id: str) -> dict:
    """Exit All Now: cancel every active sell on the trade and sell the whole position at market.

    Fail closed: refused (nothing cancelled) when the feed is stale or there is no usable book.
    The same freshness gate as a market buy, because the sell fills from the cached book.
    Any unfilled remainder is reported.
    """
    with _db() as c:
        if c.execute("SELECT 1 FROM trades WHERE id = ?", (trade_id,)).fetchone() is None:
            raise HTTPException(404, "unknown trade")
        qty, _ = ledger.position(c, trade_id)
        if qty <= 0:
            raise HTTPException(409, "no open position to exit")
        if feed_is_stale(FeedHealth.last_frame_ms, int(time.time() * 1000)):
            raise HTTPException(409, f"{FEED_STALE}: feed is stale; exit refused and nothing "
                                     "cancelled")
        row = c.execute("SELECT instrument_key FROM trades WHERE id = ?", (trade_id,)).fetchone()
        with _last_book_lock:
            snap = _last_book.get(row[0])
        if snap is None:
            raise HTTPException(409, "no usable order book for this instrument; nothing cancelled")
        try:
            res = sell_legs.exit_all(c, trade_id)
        except ledger.LedgerError as e:
            raise HTTPException(422, str(e))
        applied = st.apply_snapshot(c, res["order_id"], snap)
        return {"trade_id": trade_id, "requested_qty": qty, **res,
                "status": applied["status"], "filled_qty": applied.get("filled_qty", 0),
                "reason": applied.get("reason")}



class OrderEditIn(BaseModel):
    """Edit an unfilled order. Buys: qty, limit, validity (as before).
    Sells: qty, kind (LIMIT, MARKET or SL), limit (LIMIT), sl_kind and trigger (SL), gap
    (SL with TRAILING_GAP, which needs no trigger), validity.
    Portfolio, trade, side and filled quantity cannot be changed."""
    qty: int = Field(gt=0)
    limit_price: str | None = None
    validity: str = "GTC"
    kind: Literal["LIMIT", "MARKET", "SL", "TRIGGER"] | None = None
    sl_kind: Literal["INTRADAY_HARD", "CANDLE15_CLOSE", "DAILY_CLOSE", "TRAILING_GAP"] | None = None
    trigger_price: str | None = None
    trail_gap: str | None = None


@app.patch("/orders/{order_id}")
def edit_order(order_id: str, body: OrderEditIn) -> dict:
    """Edit an unfilled order. Each change is checked and audited."""
    with _db() as c:
        side = c.execute("SELECT side FROM orders WHERE id = ?", (order_id,)).fetchone()
        if side is None:
            raise HTTPException(404, "unknown order")
        if side[0] == "SELL":
            try:
                if body.kind is None:
                    raise HTTPException(422, "kind is required to edit a sell: LIMIT, MARKET or SL")
                trade_id = c.execute("SELECT trade_id FROM orders WHERE id = ?",
                                     (order_id,)).fetchone()[0]
                res = sell_legs.edit_sell(
                    c, order_id, body.qty, kind=body.kind, validity=body.validity,
                    limit=_dec(body.limit_price, "limit_price"), sl_kind=body.sl_kind,
                    trigger=_dec(body.trigger_price, "trigger_price"),
                    gap=_dec(body.trail_gap, "trail_gap"),
                    last_price=_last_price(c, trade_id))
            except KeyError:
                raise HTTPException(404, "unknown order")
            except sp.StopError as e:
                raise HTTPException(422, str(e))
            except ValueError as e:
                raise HTTPException(409, str(e))
            return res
        # Buy: kind LIMIT (plain limit) or TRIGGER (waits for the trigger). Omitted kind keeps the
        # order's current type, so an old client cannot turn a waiting trigger into a limit by accident.
        current = c.execute("SELECT trigger_price FROM orders WHERE id = ?", (order_id,)).fetchone()
        if body.kind not in (None, "LIMIT", "TRIGGER"):
            raise HTTPException(422, "a buy can only be LIMIT or TRIGGER")
        kind = body.kind or ("TRIGGER" if current[0] is not None else "LIMIT")
        limit = _dec(body.limit_price, "limit_price")
        if limit is None:
            raise HTTPException(422, "limit_price is required for a buy edit")
        trigger = None
        if kind == "TRIGGER":
            trigger = _dec(body.trigger_price, "trigger_price") or _dec(current[0], "trigger_price")
            if trigger is None:
                raise HTTPException(422, "a trigger buy needs a trigger price")
            if trigger <= 0 or limit < trigger:
                raise HTTPException(422, "for a BUY trigger the limit must be at or above the trigger price")
        try:
            return st.modify_buy(c, order_id, body.qty, limit, trigger=trigger,
                                 validity=body.validity)
        except KeyError:
            raise HTTPException(404, "unknown order")
        except ledger.LedgerError as e:
            raise HTTPException(422, str(e))
        except ValueError as e:
            raise HTTPException(409, str(e))


@app.post("/trades/{trade_id}/stops")
def set_trade_stop(trade_id: str, body: StopIn) -> dict:
    """Protect a trade. Before the fill: a pending stop. After the fill: a stop-loss sell.

    Setting a new stop replaces the active stop-loss (the old one is cancelled with reason
    STOP_REPLACED). The stop cannot be set while it is selling or after it has breached.
    """
    with _db() as c:
        if c.execute("SELECT 1 FROM trades WHERE id = ?", (trade_id,)).fetchone() is None:
            raise HTTPException(404, "unknown trade")
        stop_price = _dec(body.stop_price, "stop_price")
        planned = _dec(body.planned_entry, "planned_entry")
        try:
            return sell_legs.set_stop(c, trade_id, body.kind, stop_price, planned, qty=body.qty,
                                      last_price=_last_price(c, trade_id),
                                      gap=_dec(body.trail_gap, "trail_gap"))
        except sp.StopError as e:
            raise HTTPException(422, str(e))



@app.post("/eod/run/{trade_date}")
def eod_run(trade_date: str) -> dict:
    """One-shot EOD collection for a past trading day (e.g. when the 16:30 run was skipped).

    Uses the token in memory. Refuses today's date before the 15:30 close and any date that is
    not a trading day. The same collector as the 16:30 job: official close only, never a
    substitute price; daily stops are evaluated as in the scheduled run.
    """
    from datetime import date as _date, datetime as _dt
    from app.feed import market_hours as mh
    try:
        d = _date.fromisoformat(trade_date)
    except ValueError:
        raise HTTPException(422, "trade_date must be YYYY-MM-DD")
    if not mh.is_trading_day(d):
        raise HTTPException(422, f"{trade_date} is not a trading day")
    now = _dt.now(mh.IST)
    if d > now.date() or (d == now.date() and now.time() < mh.session_close(now).time()):
        raise HTTPException(409, "trade date is not closed yet")
    if _State.eod is None:
        raise HTTPException(503, "EOD scheduler not configured")
    res = _State.eod.run_once(trade_date, now)
    if res.get("skipped"):
        raise HTTPException(409, res["skipped"])
    return res

@app.get("/alerts")
def alerts() -> dict:
    """Items needing the user's attention. Each list is empty when nothing is outstanding.

    - no_book_exits: a stop-loss fired but has not filled (no usable book yet). It keeps retrying.
    - pending_eod_confirmation: a daily-close stop has no official close yet (no substitute price).
    - unfilled_remainders: a market sell closed partly filled and the rest was cancelled.
    - unprotected_positions: an open position with no active stop-loss and no pending stop.
    - matcher_failures: an order whose snapshot apply raised. Cleared by its next good snapshot.
    - expired_exits: a DAY sell expired at 15:30 with shares still open and nothing protecting them.
      origin is NEXT_SESSION_EXIT (the next-open limit of a breached daily stop) or DAY_SELL.
    """
    with _db() as c:
        no_book = [dict(r) for r in c.execute(
            "SELECT o.id AS order_id, o.trade_id, o.sl_kind, o.trigger_price, o.qty, o.filled_qty, "
            "o.triggered_at_ms FROM orders o WHERE o.sl_kind IS NOT NULL AND o.status = 'PENDING' "
            "AND o.triggered_at_ms IS NOT NULL AND o.filled_qty < o.qty ORDER BY o.id").fetchall()]
        pending = [dict(r) for r in c.execute(
            "SELECT o.id AS order_id, o.trade_id, o.trigger_price, o.eod_pending_date FROM orders o "
            "WHERE o.eod_pending_date IS NOT NULL AND o.status = 'WAITING_TRIGGER' ORDER BY o.id").fetchall()]
        unfilled = [dict(r) for r in c.execute(
            "SELECT id AS order_id, trade_id, side, qty, filled_qty, reason FROM orders "
            "WHERE status = 'CANCELLED' AND reason = 'UNFILLED_REMAINDER_CANCELLED' "
            "ORDER BY created_at_ms").fetchall()]
        unprotected = []
        trade_ids = [r[0] for r in c.execute("SELECT id FROM trades").fetchall()]
        books = ledger.books_for(c, trade_ids)
        protected = sell_legs.protected_trades(c)
        for tid in trade_ids:
            qty = books[tid][0]
            if qty <= 0 or tid in protected:
                continue
            unprotected.append({"trade_id": tid, "open_qty": qty})
        # A DAY sell that expired at the latest cutoff leaves its shares with no exit. Today's
        # expiries only: the list empties at the next trading day's cutoff, and as soon as the
        # position is closed or protected again.
        from datetime import datetime as _dt
        from app.feed import market_hours as mh
        cutoff_ms = int(mh.last_cutoff_before(_dt.now(mh.IST)).timestamp() * 1000)
        candidates = c.execute(
            "SELECT o.id AS order_id, o.trade_id, o.parent_order_id, o.qty, o.filled_qty, "
            "o.created_at_ms, o.updated_at_ms FROM orders o WHERE o.side = 'SELL' "
            "AND o.validity = 'DAY' AND o.status = 'EXPIRED' AND o.reason = 'DAY_ORDER_CUTOFF' "
            "AND o.filled_qty < o.qty AND o.updated_at_ms >= ? "
            "ORDER BY o.updated_at_ms DESC", (cutoff_ms,)).fetchall()
        held: dict[str, int] = {tid: books.get(tid, (0, None))[0]
                                for tid in {r["trade_id"] for r in candidates}}
        expired = []
        for r in candidates:
            tid = r["trade_id"]
            if held[tid] <= 0 or tid in protected:
                continue
            expired.append({**dict(r), "unfilled_qty": r["qty"] - r["filled_qty"],
                            "open_qty": held[tid],
                            "origin": "NEXT_SESSION_EXIT" if r["parent_order_id"] else "DAY_SELL"})
        # A failure whose order is no longer active is history, not an outstanding item.
        active = {r[0] for r in c.execute(
            "SELECT id FROM orders WHERE status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED')")}
        with _match_failures_lock:
            for oid in [k for k in _match_failures if k not in active]:
                _match_failures.pop(oid, None)
            failures = sorted((dict(v) for v in _match_failures.values()),
                              key=lambda x: -x["last_ms"])
        # Every row carries a symbol: a trade id means nothing to the person reading the app.
        # Two lookups for all the lists together, never one per row.
        lists = (no_book, pending, unfilled, unprotected, failures, expired)
        tids = {r["trade_id"] for lst in lists for r in lst if r.get("trade_id")}
        by_trade: dict[str, str] = {}
        if tids:
            marks = ",".join("?" * len(tids))
            by_trade = {tid: sym for tid, sym in c.execute(
                f"SELECT t.id, COALESCE(i.symbol, t.instrument_key) FROM trades t "
                f"LEFT JOIN instruments i ON i.instrument_key = t.instrument_key "
                f"WHERE t.id IN ({marks})", list(tids))}
        keys = {r["instrument_key"] for r in failures if r.get("instrument_key")}
        by_key: dict[str, str] = {}
        if keys:
            marks = ",".join("?" * len(keys))
            by_key = {k: sym for k, sym in c.execute(
                f"SELECT instrument_key, symbol FROM instruments WHERE instrument_key IN ({marks})",
                list(keys))}
        for lst in lists:
            for r in lst:
                r["symbol"] = (by_trade.get(r.get("trade_id"))
                               or by_key.get(r.get("instrument_key")))
        return {"no_book_exits": no_book, "pending_eod_confirmation": pending,
                "unfilled_remainders": unfilled, "unprotected_positions": unprotected,
                "matcher_failures": failures, "expired_exits": expired}



class PushTokenIn(BaseModel):
    token: str = Field(min_length=20)
    platform: str = "android"


@app.post("/push/token")
def push_register(body: PushTokenIn) -> dict:
    """Register this device's FCM token. The app calls it on launch and on every token refresh."""
    with _db() as c:
        push_outbox.register_token(c, body.token, body.platform)
        return {"registered": True, "tokens": len(push_outbox.live_tokens(c))}


@app.get("/push/status")
def push_status() -> dict:
    """Is push configured, how many devices, how many events are waiting."""
    with _db() as c:
        return {"enabled": fcm.enabled(), "project": fcm.project() or None,
                "tokens": len(push_outbox.live_tokens(c)),
                "pending_events": len(push_outbox.pending(c, limit=1000))}


@app.post("/push/test")
def push_test() -> dict:
    """Send a test notification to every registered device. Used once after setup."""
    if not fcm.enabled():
        raise HTTPException(409, "push is not configured (LEAP_FCM_PROJECT unset)")
    with _db() as c:
        tokens = push_outbox.live_tokens(c)
        if not tokens:
            raise HTTPException(409, "no device token registered yet")
        results = []
        for t in tokens:
            ok, err = fcm.send(t, "Leap test", "Push works. Tapping opens Alerts.", {"route": "alerts"})
            if err == "UNREGISTERED":
                push_outbox.mark_token_dead(c, t)
            results.append({"delivered": ok, "error": err})
        return {"tokens": len(tokens), "results": results}


@app.post("/snapshots/{instrument_key}")
def apply_depth(instrument_key: str, body: DepthIn) -> dict:
    """Apply one depth update to every active order on this instrument.

    The caller is the feed boundary. Stale or crossed books are refused by the store.
    Freshness gate: if the feed has been silent (no frame of any kind) for longer than
    FEED_MAX_AGE_MS, matching is refused with FEED_STALE. Fail closed: with no feed
    heartbeat recorded yet, nothing matches.
    """
    now = int(time.time() * 1000)
    if feed_is_stale(FeedHealth.last_frame_ms, now):
        return {"orders_checked": 0, "results": {}, "refused": FEED_STALE,
                "feed_age_ms": None if FeedHealth.last_frame_ms is None else now - FeedHealth.last_frame_ms}
    snap = DepthSnapshot(
        snapshot_id=body.snapshot_id,
        instrument_key=instrument_key,
        exchange_ts_ms=body.exchange_ts_ms,
        receive_ts_ms=body.receive_ts_ms,
        bids=tuple(Level(_dec(p, "bid price"), q) for p, q in body.bids),
        asks=tuple(Level(_dec(p, "ask price"), q) for p, q in body.asks),
    )
    return match_instrument(instrument_key, snap)


def _activate_triggers(instrument_key: str, ltp) -> None:
    """LTP-driven trigger activation. Runs on every quote before matching (feed thread)."""
    with _db() as c:
        st.activate_triggers(c, instrument_key, Decimal(str(ltp)))


class TriggerIn(BaseModel):
    trade_id: str
    qty: int = Field(gt=0)
    limit_price: str
    trigger_price: str
    validity: str = "GTC"


@app.post("/orders/trigger")
def place_trigger(body: TriggerIn) -> dict:
    """BUY LIMIT trigger: waits until LTP >= trigger, then acts as a limit buy.

    Stored with no cash reserved. Limit must be at or above the trigger.
    """
    with _db() as c:
        limit = _dec(body.limit_price, "limit_price")
        trig = _dec(body.trigger_price, "trigger_price")
        try:
            oid = st.place_trigger_order(c, body.trade_id, body.qty, limit, trig, body.validity)
        except ValueError as e:
            raise HTTPException(422, str(e))
        except sqlite3.IntegrityError as e:
            raise HTTPException(400, f"rejected by store: {e}")
        return {"order_id": oid, "status": "WAITING_TRIGGER", "trigger_price": str(trig)}


# Last usable depth per instrument. A manual exit sells against this book. It is refused when
# absent, crossed, or empty. It is never priced from LTP.
_last_book: dict[str, DepthSnapshot] = {}
_last_book_lock = threading.Lock()


def _forget_book(instrument_key: str | None = None) -> None:
    """Drop cached depth: after a feed gap (frames were lost, the book predates them) or a restart.

    A book from before an outage must never fill an exit after the feed comes back. Per-instrument
    age is NOT gated: a quiet symbol legitimately holds an old book while the feed is alive.
    """
    with _last_book_lock:
        if instrument_key is None:
            _last_book.clear()
        else:
            _last_book.pop(instrument_key, None)


# Serialises market buys: cash check + insert + match must not interleave with another buy.
_market_lock = threading.Lock()


def _remember_book(instrument_key: str, snap: DepthSnapshot) -> None:
    from app.engine.matching import book_refusal
    if book_refusal(snap) is None:
        with _last_book_lock:
            _last_book[instrument_key] = snap


# Matching failures: one record per order whose snapshot apply raised, cleared by the next
# successful snapshot for that order. An order that fills later stops alerting on its own.
# In memory: a restart drops the record along with the condition it describes.
MATCH_FAILURES_MAX = 50
_match_failures: dict[str, dict] = {}
_match_failures_lock = threading.Lock()


def _record_match_failure(conn, order_id: str, instrument_key: str, exc: Exception) -> None:
    """Record a failed snapshot apply. The first failure per order also writes one audit row:
    durable evidence that survives a restart, without a row per failing tick."""
    now = int(time.time() * 1000)
    err = f"{type(exc).__name__}: {exc}"
    with _match_failures_lock:
        cur = _match_failures.get(order_id)
        first = cur is None
        if first:
            if len(_match_failures) >= MATCH_FAILURES_MAX:
                oldest = min(_match_failures, key=lambda k: _match_failures[k]["last_ms"])
                _match_failures.pop(oldest, None)
            _match_failures[order_id] = {"order_id": order_id, "instrument_key": instrument_key,
                                         "error": err, "count": 1,
                                         "first_ms": now, "last_ms": now}
        else:
            cur["count"] += 1
            cur["last_ms"] = now
            cur["error"] = err
    if first:
        try:
            st._audit(conn, "MATCH_FAILED", order_id, f"instrument={instrument_key} {err}")
        except sqlite3.Error:
            pass  # the alert still records it; a failed audit write must not hide the failure


def _clear_match_failure(order_id: str) -> None:
    with _match_failures_lock:
        _match_failures.pop(order_id, None)


def reset_match_failures() -> None:
    """Test helper: start from an empty registry."""
    with _match_failures_lock:
        _match_failures.clear()


def match_instrument(instrument_key: str, snap: DepthSnapshot) -> dict:
    """Match every active order on this instrument against one snapshot.

    One order failing must not stop the others: the failure is recorded for /alerts and the
    remaining orders are still matched against this snapshot. This is the 25 Nov lesson (a
    broken write path looked like a quiet market for hours).
    """
    _remember_book(instrument_key, snap)
    with _db() as c:
        orders = c.execute(
            "SELECT o.id FROM orders o JOIN trades t ON t.id=o.trade_id "
            "WHERE t.instrument_key=? AND o.status IN ('PENDING','PARTIALLY_FILLED') "
            "ORDER BY o.created_at_ms", (instrument_key,)).fetchall()
        results = {}
        for (oid,) in orders:
            try:
                results[oid] = st.apply_snapshot(c, oid, snap)
            except Exception as exc:  # noqa: BLE001 - recorded for /alerts; matching continues
                log.exception("matching failed for order %s (%s)", oid, instrument_key)
                _record_match_failure(c, oid, instrument_key, exc)
                results[oid] = {"status": "ERROR", "fills": 0, "error": str(exc)}
            else:
                _clear_match_failure(oid)
        return {"orders_checked": len(results), "results": results}


def _avg_fill_price(rows) -> str | None:
    """Quantity-weighted average of execution prices, 2 decimals, as a string.

    Computed in Decimal: executions.price is TEXT, and a SQL AVG would go through float.
    Partial fills count too; the average is over the quantity filled so far.
    """
    total_qty = 0
    notional = Decimal("0")
    for price, qty in rows:
        notional += Decimal(price) * qty
        total_qty += qty
    if total_qty == 0:
        return None
    return str((notional / total_qty).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


@app.get("/orders/{order_id}")
def get_order(order_id: str) -> dict:
    with _db() as c:
        o = c.execute("SELECT id, trade_id, side, order_type, qty, limit_price, status, "
                      "filled_qty, reason, validity, trigger_price FROM orders WHERE id=?",
                      (order_id,)).fetchone()
        if o is None:
            raise HTTPException(404, "unknown order")
        fills = c.execute("SELECT price, qty, level_index, snapshot_id FROM executions "
                          "WHERE order_id=? ORDER BY id", (order_id,)).fetchall()
        return {"order_id": o[0], "trade_id": o[1], "side": o[2], "order_type": o[3],
                "qty": o[4], "limit_price": o[5], "status": o[6], "filled_qty": o[7],
                "reason": o[8], "validity": o[9], "trigger_price": o[10],
                "avg_fill_price": _avg_fill_price([(p, q) for p, q, _l, _s in fills]),
                "fills": [dict(price=p, qty=q, level=l, snapshot_id=s) for p, q, l, s in fills]}


@app.get("/orders")
def list_orders(portfolio_id: str | None = None, trade_id: str | None = None) -> list[dict]:
    """Orders for a portfolio or a trade, newest first. Used by the Orders screen."""
    if portfolio_id is None and trade_id is None:
        raise HTTPException(400, "give portfolio_id or trade_id")
    with _db() as c:
        cols = ("SELECT o.id, o.trade_id, o.side, o.order_type, o.qty, o.limit_price, "
                "o.validity, o.status, o.filled_qty, o.reason, o.created_at_ms, o.trigger_price, "
                "o.sl_kind, o.parent_order_id, o.breached_on, o.eod_pending_date, o.triggered_at_ms, "
                "o.trail_gap, o.hwm_price, "
                "(SELECT MAX(e.created_at_ms) FROM executions e WHERE e.order_id = o.id) AS filled_at_ms, "
                "COALESCE(i.symbol, t.instrument_key) AS symbol, p.name AS portfolio "
                "FROM orders o JOIN trades t ON t.id = o.trade_id "
                "JOIN portfolios p ON p.id = t.portfolio_id "
                "LEFT JOIN instruments i ON i.instrument_key = t.instrument_key ")
        if trade_id is not None:
            rows = c.execute(cols + "WHERE o.trade_id = ? ORDER BY o.created_at_ms DESC",
                             (trade_id,)).fetchall()
        else:
            rows = c.execute(cols + "WHERE t.portfolio_id = ? ORDER BY o.created_at_ms DESC",
                             (portfolio_id,)).fetchall()
        out = [dict(r) for r in rows]
        # One query for every fill price in the list, grouped by order (no per-order queries).
        by_order: dict[str, list] = {}
        if out:
            ids = [r["id"] for r in out]
            marks = ",".join("?" * len(ids))
            for oid, price, qty in c.execute(
                    f"SELECT order_id, price, qty FROM executions WHERE order_id IN ({marks})", ids):
                by_order.setdefault(oid, []).append((price, qty))
        for r in out:
            r["avg_fill_price"] = _avg_fill_price(by_order.get(r["id"], []))
        # Protection per trade, so an edit sheet can show a stop set before the entry fills.
        # One lookup per distinct trade, not per order.
        stops: dict[str, dict | None] = {}
        for r in out:
            tid = r["trade_id"]
            if tid not in stops:
                stops[tid] = sell_legs.current_stop(c, tid)
            r["stop"] = stops[tid]
        return out


@app.get("/trades")
def list_trades(portfolio_id: str) -> list[dict]:
    """Trades in a portfolio, with open quantity derived from executions."""
    with _db() as c:
        rows = c.execute("SELECT t.id, t.instrument_key, t.thesis, t.status, t.realized_gross, "
                         "t.closed_at_ms, COALESCE(i.symbol, t.instrument_key) AS symbol "
                         "FROM trades t LEFT JOIN instruments i ON i.instrument_key = t.instrument_key "
                         "WHERE t.portfolio_id = ? ORDER BY t.created_at_ms DESC",
                         (portfolio_id,)).fetchall()
        ids = [r["id"] for r in rows]
        # Three batch reads instead of three queries per trade: this screen lists every trade.
        books = ledger.books_for(c, ids)
        opened_at = {tid: ts for tid, ts in c.execute(
            "SELECT trade_id, MIN(created_at_ms) FROM executions WHERE side = 'BUY' "
            "GROUP BY trade_id")}
        stopped = {tid for (tid,) in c.execute(
            "SELECT DISTINCT trade_id FROM orders WHERE side = 'SELL' AND sl_kind IS NOT NULL "
            "AND triggered_at_ms IS NOT NULL")}
        # Anything still working on the trade: a resting order or a pre-fill stop. A trade with no
        # fills and nothing live is an idea whose order was cancelled — not an open position.
        live = {tid for (tid,) in c.execute(
            "SELECT DISTINCT trade_id FROM orders "
            "WHERE status IN ('WAITING_TRIGGER','PENDING','PARTIALLY_FILLED')")}
        live |= {tid for (tid,) in c.execute("SELECT trade_id FROM pending_stops")}
        # Entry and exit prices: quantity-weighted average of the buys and of the sells. One
        # query for the whole list. avg_cost is None once a trade is closed, so the closed card
        # reads these instead; exit_price is None until something is sold.
        buys: dict[str, list] = {}
        sells: dict[str, list] = {}
        if ids:
            marks = ",".join("?" * len(ids))
            for tid, side, price, qty in c.execute(
                    f"SELECT trade_id, side, price, qty FROM executions "
                    f"WHERE trade_id IN ({marks})", ids):
                (buys if side == "BUY" else sells).setdefault(tid, []).append((price, qty))
        out = []
        charges_by_trade = charge_store.by_trade(c, portfolio_id)
        for r in rows:
            qty, avg = books[r["id"]][:2]
            charges = charges_by_trade.get(r["id"], D0)
            gross = Decimal(r["realized_gross"]) if r["realized_gross"] is not None else D0
            opened = opened_at.get(r["id"])
            # Exit method: a fired stop-loss sell, or a manual sell (limit, market or exit-all).
            exit_how = None
            if r["status"] == "CLOSED":
                exit_how = "STOP" if r["id"] in stopped else "MANUAL"
            out.append({"trade_id": r["id"], "instrument_key": r["instrument_key"],
                        "symbol": r["symbol"], "thesis": r["thesis"], "status": r["status"],
                        "open_qty": qty, "avg_cost": None if avg is None else str(avg),
                        "entry_price": _avg_fill_price(buys.get(r["id"], [])),
                        "exit_price": _avg_fill_price(sells.get(r["id"], [])),
                        "realised_gross": r["realized_gross"], "opened_at_ms": opened,
                        "charges": str(charges.quantize(D("0.01"), rounding=ROUND_HALF_UP)),
                        "realised_net": str((gross - charges).quantize(D("0.01"), rounding=ROUND_HALF_UP)),
                        "closed_at_ms": r["closed_at_ms"], "exit_how": exit_how,
                        "has_live_order": r["id"] in live})
        # Newest exit first; trades still open have no exit date and sort after the closed ones.
        out.sort(key=lambda x: (x["closed_at_ms"] is None, -(x["closed_at_ms"] or 0)))
        return out


@app.get("/fills")
def instrument_fills(instrument_key: str) -> dict:
    """Buy and sell fills for one instrument, across all portfolios, for the chart's marks.

    One entry per order at its quantity-weighted average fill price and the time of its last
    fill: one order can fill across many depth levels, and one dot per order reads better than
    a cluster of dots per level. `levels` holds each trade's average entry and exit prices —
    the same averages as /trades entry_price/exit_price — for the thin lines on the chart.
    """
    with _db() as c:
        rows = c.execute(
            "SELECT e.order_id, e.trade_id, e.side, e.price, e.qty, e.created_at_ms "
            "FROM executions e JOIN trades t ON t.id = e.trade_id "
            "WHERE t.instrument_key = ? ORDER BY e.id", (instrument_key,)).fetchall()
    by_order: dict[str, dict] = {}
    buys: dict[str, list] = {}
    sells: dict[str, list] = {}
    for r in rows:
        o = by_order.setdefault(r["order_id"], {"trade_id": r["trade_id"], "side": r["side"],
                                                "rows": [], "ts_ms": r["created_at_ms"]})
        o["rows"].append((r["price"], r["qty"]))
        o["ts_ms"] = max(o["ts_ms"], r["created_at_ms"])
        (buys if r["side"] == "BUY" else sells).setdefault(r["trade_id"], []).append(
            (r["price"], r["qty"]))
    fills = [{"order_id": oid, "trade_id": o["trade_id"], "side": o["side"],
              "price": _avg_fill_price(o["rows"]), "qty": sum(q for _, q in o["rows"]),
              "ts_ms": o["ts_ms"]} for oid, o in by_order.items()]
    levels = []
    for tid in dict.fromkeys(f["trade_id"] for f in fills):
        trade_fills = [f for f in fills if f["trade_id"] == tid]
        # The segment anchors: an entry line starts at the first buy order's bar; an exit line
        # starts at the last sell order's bar (the one that closed the trade).
        anchors = {"ENTRY": [f for f in trade_fills if f["side"] == "BUY"],
                   "EXIT": [f for f in trade_fills if f["side"] == "SELL"]}
        for kind, book in (("ENTRY", buys), ("EXIT", sells)):
            avg = _avg_fill_price(book.get(tid, []))
            if avg is not None:
                rows = anchors[kind]
                ts = rows[0]["ts_ms"] if kind == "ENTRY" else rows[-1]["ts_ms"]
                levels.append({"trade_id": tid, "kind": kind, "price": avg, "ts_ms": ts})
    return {"instrument_key": instrument_key, "fills": fills, "levels": levels}


@app.get("/ledger")
def cash_ledger(portfolio_id: str, limit: int = 100) -> dict:
    """Every event that moved portfolio cash, oldest first, with a running balance.

    Three sources, all append-only: the opening capital, executions (fills), and charges (one row
    per component, which is where the breakup lives). The balance is computed over every row and
    the response carries the newest `limit` rows, so a long history still ties to `cash`.
    """
    with _db() as c:
        pf = c.execute("SELECT name, initial_capital, created_at_ms FROM portfolios WHERE id = ?",
                       (portfolio_id,)).fetchone()
        if pf is None:
            raise HTTPException(404, "unknown portfolio")
        rows = [{"ts_ms": pf[2], "kind": "CAPITAL", "component": None, "trade_id": None,
                 "symbol": None, "detail": "opening capital", "amount": str(Decimal(pf[1]))}]
        for side, price, qty, ts, tid, sym in c.execute(
                "SELECT e.side, e.price, e.qty, e.created_at_ms, e.trade_id, "
                "COALESCE(i.symbol, t.instrument_key) FROM executions e "
                "JOIN trades t ON t.id = e.trade_id "
                "LEFT JOIN instruments i ON i.instrument_key = t.instrument_key "
                "WHERE t.portfolio_id = ?", (portfolio_id,)):
            value = Decimal(price) * qty
            rows.append({"ts_ms": ts, "kind": side, "component": None, "trade_id": tid,
                         "symbol": sym, "detail": f"{qty} @ {price}",
                         "amount": str(-value if side == "BUY" else value)})
        for ts, kind, amount, basis, tid, sym in c.execute(
                "SELECT ch.created_at_ms, ch.kind, ch.amount, ch.basis, ch.trade_id, "
                "COALESCE(i.symbol, ch.instrument_key) FROM charges ch "
                "LEFT JOIN instruments i ON i.instrument_key = ch.instrument_key "
                "WHERE ch.portfolio_id = ?", (portfolio_id,)):
            rows.append({"ts_ms": ts, "kind": "CHARGE", "component": kind, "trade_id": tid,
                         "symbol": sym, "detail": basis, "amount": str(-Decimal(amount))})
        rows.sort(key=lambda r: (r["ts_ms"], 0 if r["kind"] == "CAPITAL" else 1))
        balance = D0
        by_component: dict[str, Decimal] = {}
        for r in rows:
            balance += Decimal(r["amount"])
            r["balance"] = str(balance.quantize(D("0.01"), rounding=ROUND_HALF_UP))
            if r["kind"] == "CHARGE":
                by_component[r["component"]] = by_component.get(r["component"], D0) + Decimal(r["amount"])
        return {"portfolio_id": portfolio_id, "name": pf[0],
                "initial_capital": str(Decimal(pf[1])),
                "cash": str(balance.quantize(D("0.01"), rounding=ROUND_HALF_UP)),
                "rows": rows[-limit:] if limit > 0 else rows,
                "charges_by_component": [
                    {"component": k, "amount": str(-v.quantize(D("0.01"), rounding=ROUND_HALF_UP))}
                    for k, v in sorted(by_component.items())]}


@app.get("/watchlist")
def watchlist() -> list[dict]:
    """Instrument keys the feed subscribes to (config/watchlist.txt)."""
    return [{"instrument_key": k} for k in _watchlist_keys()]


@app.get("/feed/status")
def feed_status() -> dict:
    """Whether the feed runner is running and when the last frame arrived. For the app's status bar."""
    now = int(time.time() * 1000)
    last = FeedHealth.last_frame_ms
    rec = _State.recorder
    return {"runner_running": _State.runner is not None,
            "token_set": _State.token is not None,
            "recording": None if rec is None else {"file": rec.path.name, "frames": rec.frames},
            "last_frame_ms": last,
            "feed_age_ms": None if last is None else now - last,
            "feed_stale": feed_is_stale(last, now)}


# ---------- token check and watchlists ----------

WATCHLIST_NAMES = PORTFOLIOS  # one list: a watchlist tab exists for every portfolio
INSTRUMENT_MASTER = Path(__file__).resolve().parents[2] / "archive" / "NSE.json.gz"
_master_cache: dict | None = None
_master_stamp: tuple[float, int] | None = None


def _master() -> dict:
    """Equity instruments from the NSE master, keyed by trading symbol.

    Two series are equity the owner can actually trade: EQ (normal) and BE (trade-for-trade:
    delivery only, no same-day square-off on the exchange). BE rows carry t2t=True so the app can
    label them instead of pretending they behave like EQ. Every other NSE_EQ series in the dump is
    debt, government paper or SME lots, not an equity.

    Reloaded when the file's mtime or size changes, so the monthly refresh (scripts/
    refresh_instrument_master.py) takes effect at the swap without a service restart. A missing file
    keeps serving the loaded copy rather than blanking the add box.
    """
    global _master_cache, _master_stamp
    try:
        st = INSTRUMENT_MASTER.stat()
        stamp: tuple[float, int] | None = (st.st_mtime, st.st_size)
    except OSError:
        stamp = None
    if _master_cache is None or (stamp is not None and stamp != _master_stamp):
        import gzip
        import json
        with gzip.open(INSTRUMENT_MASTER, "rt", encoding="utf-8") as f:
            rows = json.load(f)
        cache = {}
        for r in rows:
            if r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", "BE"):
                cache.setdefault(r["trading_symbol"].upper(),
                                 {"instrument_key": r["instrument_key"],
                                  "name": r.get("name"),
                                  "t2t": r.get("instrument_type") == "BE"})
        _master_cache = cache
        _master_stamp = stamp
    return _master_cache


def _ensure_watchlists(c) -> None:
    have = {r[0] for r in c.execute("SELECT name FROM watchlists").fetchall()}
    for name in WATCHLIST_NAMES:
        if name in have:
            continue
        c.execute("INSERT OR IGNORE INTO watchlists(name, created_at_ms) VALUES (?, ?)",
                  (name, int(time.time() * 1000)))


@app.get("/session/check")
def session_check() -> dict:
    """Does the token in memory reach Upstox and get accepted? Returns a status, never the token."""
    tok = _State.token
    if tok is None:
        return {"token_set": False, "upstox_ok": False, "reason": "no token set"}
    try:
        res = upstox_rest.check_token(tok)
    except upstox_rest.UpstoxError as e:
        return {"token_set": True, "upstox_ok": False, "upstox_status": e.status, "reason": e.reason}
    return {"token_set": True, "upstox_ok": True, "user_type": res.get("user_type")}


@app.get("/watchlists")
def get_watchlists() -> list[dict]:
    with _db() as c:
        _ensure_watchlists(c)
        out = []
        for name in WATCHLIST_NAMES:
            items = c.execute("SELECT instrument_key, symbol FROM watchlist_items "
                              "WHERE watchlist_name = ? ORDER BY position, symbol", (name,)).fetchall()
            out.append({"name": name, "items": [dict(r) for r in items]})
        return out


@app.get("/instruments/search")
def search_instruments(q: str = "", limit: int = 5) -> list[dict]:
    """NSE equity suggestions for the add-symbol box.

    Symbol prefix first, then any substring of the symbol or the company name, so typing the name
    works too. Fewer than two characters returns nothing: that is what a human is still typing.
    """
    term = q.strip().upper()
    if len(term) < 2:
        return []
    starts, contains = [], []
    for sym, hit in _master().items():
        if sym.startswith(term):
            starts.append((sym, hit))
        elif term in sym or term in (hit.get("name") or "").upper():
            contains.append((sym, hit))
    starts.sort()
    contains.sort()
    out = []
    for sym, hit in (starts + contains)[:max(1, min(limit, 10))]:
        out.append({"symbol": sym, "name": hit.get("name"),
                    "instrument_key": hit["instrument_key"],
                    **({"t2t": True} if hit.get("t2t") else {})})
    return out


class WatchAddIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=30)


@app.post("/watchlists/{name}/items")
def add_watch_item(name: str, body: WatchAddIn) -> dict:
    if name not in WATCHLIST_NAMES:
        raise HTTPException(404, f"unknown watchlist {name}")
    sym = body.symbol.strip().upper()
    hit = _master().get(sym)
    if hit is None:
        raise HTTPException(404, f"{sym} is not an NSE equity in the instrument master")
    with _db() as c:
        _ensure_watchlists(c)
        c.execute("INSERT OR IGNORE INTO watchlist_items(watchlist_name, instrument_key, symbol, "
                  "added_at_ms, position) VALUES (?, ?, ?, ?, "
                  "(SELECT COALESCE(MAX(position), -1) + 1 FROM watchlist_items WHERE watchlist_name = ?))",
                  (name, hit["instrument_key"], sym, int(time.time() * 1000), name))
        _subscribe_live(hit["instrument_key"])
        return {"watchlist": name, "instrument_key": hit["instrument_key"], "symbol": sym}


@app.delete("/watchlists/{name}/items/{symbol}")
def remove_watch_item(name: str, symbol: str) -> dict:
    if name not in WATCHLIST_NAMES:
        raise HTTPException(404, f"unknown watchlist {name}")
    with _db() as c:
        cur = c.execute("DELETE FROM watchlist_items WHERE watchlist_name = ? AND symbol = ?",
                        (name, symbol.strip().upper()))
        if cur.rowcount == 0:
            raise HTTPException(404, "not in this watchlist")
        return {"watchlist": name, "removed": symbol.strip().upper()}


class WatchReorderIn(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=200)


@app.put("/watchlists/{name}/order")
def reorder_watchlist(name: str, body: WatchReorderIn) -> dict:
    """Set the display order of a watchlist. Must list exactly the symbols the list holds."""
    if name not in WATCHLIST_NAMES:
        raise HTTPException(404, f"unknown watchlist {name}")
    wanted = [s.strip().upper() for s in body.symbols]
    if len(set(wanted)) != len(wanted):
        raise HTTPException(422, "duplicate symbol in order")
    with _db() as c:
        current = {r[0] for r in c.execute(
            "SELECT symbol FROM watchlist_items WHERE watchlist_name = ?", (name,))}
        if set(wanted) != current:
            raise HTTPException(422, "order must list exactly the symbols in this watchlist")
        with st._tx(c):
            for pos, sym in enumerate(wanted):
                c.execute("UPDATE watchlist_items SET position = ? WHERE watchlist_name = ? "
                          "AND symbol = ?", (pos, name, sym))
        return {"watchlist": name, "symbols": wanted}


@app.get("/watchlists/{name}/quotes")
def watchlist_quotes(name: str) -> dict:
    """Price for each symbol in a watchlist: the shared price rule (feed or REST, see
    app/feed/prices.py). Change figures come from the REST quote; the app shows only the price."""
    if name not in WATCHLIST_NAMES:
        raise HTTPException(404, f"unknown watchlist {name}")
    with _db() as c:
        _ensure_watchlists(c)
        items = [dict(r) for r in c.execute(
            "SELECT instrument_key, symbol FROM watchlist_items WHERE watchlist_name = ? "
            "ORDER BY position, symbol", (name,)).fetchall()]
    now = int(time.time() * 1000)
    if not items:
        return {"watchlist": name, "quotes": [], "as_of_ms": now}
    keys = [i["instrument_key"] for i in items]
    rest = _rest_quotes(keys, strict=True)
    prices = _prices_for_keys(keys, rest=rest)
    rows = []
    for i in items:
        k = i["instrument_key"]
        p = prices.get(k)
        q = rest.get(k, {})
        rows.append({"symbol": i["symbol"], "instrument_key": k,
                     "ltp": None if p is None else str(p.price),
                     "prev_close": q.get("prev_close"), "change": q.get("change"),
                     "change_pct": q.get("change_pct"),
                     "price_status": None if p is None else p.status,
                     "price_source": None if p is None else p.source,
                     "price_trade_ms": None if p is None else p.trade_ms})
    return {"watchlist": name, "quotes": rows, "as_of_ms": now}


# ---------- chart candles ----------

CANDLES_CACHE_MS = 20_000
CANDLES_MAX_BARS = 1500
# Small in-process cache keyed by what was asked for. It exists to stop a frame flip from hitting
# Upstox twice, not to survive a restart: the REST call is free, the round trip is what costs.
_candles_cache: dict[tuple, tuple[int, list[dict]]] = {}
_candles_lock = threading.Lock()


def _reset_candles_cache() -> None:
    """Test helper."""
    with _candles_lock:
        _candles_cache.clear()


@app.get("/candles/{instrument_key}")
def candles(instrument_key: str, interval: str = "day", bars: int = 60,
            before: str | None = None, fresh: bool = False) -> dict:
    """Candles for the chart, from Upstox REST only.

    `interval` is day, week, 5m, 15m or 75m. `bars` is how many candles to return, newest last.
    `before` (YYYY-MM-DD) pages backwards: the window ends on that date instead of today.
    `fresh` skips the short cache, for an owner who tapped refresh and expects the newest bar.

    Completed bars come from the historical candle endpoint; when the window includes today, the
    running session's bars come from the intraday endpoint, because the historical one has no bars
    for a session still in progress. The last bar is then folded together with the live mark, so
    the candle in progress moves with the price.

    No local store and no warehouse: with no token this answers 401 and the chart stays empty,
    which is the owner's decision rather than a gap to paper over.
    """
    if interval not in upstox_candles.INTERVALS:
        raise HTTPException(422, f"interval must be one of {sorted(upstox_candles.INTERVALS)}")
    if bars < 1 or bars > CANDLES_MAX_BARS:
        raise HTTPException(422, f"bars must be between 1 and {CANDLES_MAX_BARS}")
    before_date = None
    if before is not None:
        try:
            before_date = dt.date.fromisoformat(before)
        except ValueError:
            raise HTTPException(422, "before must be YYYY-MM-DD")
    token = _State.token
    if token is None:
        raise HTTPException(401, "no token: the chart needs today's Upstox token")

    cache_key = (instrument_key, interval, bars, before)
    now_ms = int(time.time() * 1000)
    with _candles_lock:
        hit = None if fresh else _candles_cache.get(cache_key)
    if hit is not None and now_ms - hit[0] < CANDLES_CACHE_MS:
        rows = hit[1]
    else:
        try:
            rows = upstox_candles.bars_for(token, instrument_key, interval, bars, before_date)
        except upstox_candles.UpstoxError as e:
            raise HTTPException(e.status or 502, e.reason)
        with _candles_lock:
            _candles_cache[cache_key] = (now_ms, rows)
            for stale in [k for k, v in _candles_cache.items() if now_ms - v[0] > 4 * CANDLES_CACHE_MS]:
                _candles_cache.pop(stale, None)

    book = _State.marks
    mark = book.latest(instrument_key) if book is not None else None
    shown = upstox_candles.apply_live(rows, None if mark is None else mark[0])
    return {"instrument_key": instrument_key, "interval": interval,
            "bars": shown, "live_from_mark": bool(shown is not rows),
            "source": "upstox-rest", "as_of_ms": now_ms}
