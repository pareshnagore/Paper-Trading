"""Transaction charges for paper fills, modelled on Upstox equity rates (NSE).

Charges are *events*: rows appended when a fill lands, never edited. Portfolio cash subtracts
them, so every figure the app shows is net of what a real Upstox account would have paid.

Rates (Upstox brokerage calculator, equity, NSE):
- brokerage        Rs 20 per executed order, both sides, delivery and intraday.
                   Upstox's intraday rate is 'Rs 20 or 0.1%, whichever is lower'; the two agree
                   at every order value of Rs 20,000 and above, which is the whole use case here.
- STT              delivery 0.1% of value on buy and on sell; intraday 0.025% on the sell only.
- exchange         NSE equity 0.00345% of value, both sides.
- SEBI             0.0001% of value, both sides.
- GST              18% of (brokerage + exchange + SEBI).
- stamp duty       buy side only: 0.015% delivery, 0.003% intraday.
- DP               Rs 13.5 + 18% GST = Rs 15.93 per scrip per sell day, delivery sells only.

Delivery versus intraday is decided per share, not per order: a sell consumes the shares held
first-in-first-out, and a share bought earlier on the same IST day is intraday, anything older is
delivery. A mixed sell therefore splits its STT and stamp duty.

What is charged when, and why:
- a BUY fill is charged brokerage, exchange, SEBI and GST immediately (all certain at that instant);
- STT and stamp duty depend on how long the shares are held, so they are charged on the SELL that
  consumes them, for both legs (sell STT, plus the buy-side STT/stamp of the matched shares).
That keeps the ledger append-only: no charge row is ever revised or refunded. While a position is
open its cash is therefore overstated by the buy-side STT and stamp that will be charged on exit;
the readout reports that as `charges_pending` so the figure is visible rather than implied.

Pure: no database, no clock. The caller supplies executions in chronological order.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import datetime as _dt

from app.feed import market_hours as mh

D0 = Decimal("0")
CENT = Decimal("0.01")

CONFIG = {
    "brokerage_per_order": Decimal("20"),
    "stt_delivery": Decimal("0.001"),
    "stt_intraday_sell": Decimal("0.00025"),
    "exchange": Decimal("0.0000345"),
    "sebi": Decimal("0.000001"),
    "gst": Decimal("0.18"),
    "stamp_delivery": Decimal("0.00015"),
    "stamp_intraday": Decimal("0.00003"),
    "dp_per_scrip": Decimal("13.5"),
    "dp_gst": Decimal("0.18"),
}

# Charge component names. Every row the store writes uses one of these.
BROKERAGE = "BROKERAGE"
STT_BUY = "STT_BUY"
STT_SELL = "STT_SELL"
EXCHANGE = "EXCHANGE"
SEBI = "SEBI"
GST = "GST"
STAMP_BUY = "STAMP_BUY"
DP = "DP"

KINDS = (BROKERAGE, STT_BUY, STT_SELL, EXCHANGE, SEBI, GST, STAMP_BUY, DP)


def _q(value: Decimal) -> Decimal:
    """Two places, half up: the rule every broker statement uses."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def ist_day(ms: int) -> str:
    """The IST calendar day of an epoch-millisecond instant, as YYYY-MM-DD."""
    return _dt.datetime.fromtimestamp(ms / 1000, mh.IST).date().isoformat()


def dp_total(config: dict | None = None) -> Decimal:
    c = CONFIG if config is None else config
    return _q(c["dp_per_scrip"] * (1 + c["dp_gst"]))


def compute(executions, instrument_key: str | None = None, config: dict | None = None,
            instrument_label: str | None = None) -> list[dict]:
    """Charge rows for one trade's executions, oldest first.

    Each row: {execution_id, order_id, kind, amount, basis, day, dp_key}.
    `dp_key` is set only on DP rows, so the caller can keep one DP charge per (instrument, day)
    across every trade in the portfolio. `instrument_label` is what a reader sees in the DP line
    (the symbol); it falls back to the instrument key, which is what the caller passed.
    """
    c = CONFIG if config is None else config
    rows: list[dict] = []
    lots: list[dict] = []          # FIFO: {"qty", "price", "day"} of shares still held
    seen_orders: set[str] = set()
    dp_days: set[str] = set()      # days this trade already paid DP on

    def add(exec_id, order_id, kind, amount, basis, day, dp_key=None):
        amount = _q(amount)
        if amount <= D0:
            return
        rows.append({"execution_id": exec_id, "order_id": order_id, "kind": kind,
                     "amount": amount, "basis": basis, "day": day, "dp_key": dp_key})

    for e in executions:
        eid, oid = e["id"], e["order_id"]
        side = e["side"]
        price, qty = Decimal(str(e["price"])), int(e["qty"])
        day = ist_day(int(e["created_at_ms"]))
        notional = price * qty

        # Brokerage is per executed order, not per fill: a part-filled order pays once.
        first_fill = oid not in seen_orders
        brokerage = c["brokerage_per_order"] if first_fill else D0
        if first_fill:
            seen_orders.add(oid)
            add(eid, oid, BROKERAGE, brokerage, f"{side} order {oid[:8]}", day)

        exchange = notional * c["exchange"]
        sebi = notional * c["sebi"]
        add(eid, oid, EXCHANGE, exchange, f"{side} {qty} @ {price}", day)
        add(eid, oid, SEBI, sebi, f"{side} {qty} @ {price}", day)
        add(eid, oid, GST, (brokerage + exchange + sebi) * c["gst"],
            "18% on brokerage + exchange + SEBI", day)

        if side == "BUY":
            lots.append({"qty": qty, "price": price, "day": day})
            continue

        # Sell: consume held shares FIFO and split them by how long they were held.
        left = qty
        intra_qty = deliv_qty = 0
        intra_value = deliv_value = D0
        while left > 0 and lots:
            lot = lots[0]
            take = min(left, lot["qty"])
            if lot["day"] == day:
                intra_qty += take
                intra_value += lot["price"] * take
            else:
                deliv_qty += take
                deliv_value += lot["price"] * take
            lot["qty"] -= take
            left -= take
            if lot["qty"] == 0:
                lots.pop(0)
        if left > 0:
            # More sold than bought (data error): treat the excess as delivery at the sell price,
            # which charges the most rather than the least. Never silently free.
            deliv_qty += left
            deliv_value += price * left

        add(eid, oid, STT_SELL,
            intra_qty * price * c["stt_intraday_sell"] + deliv_qty * price * c["stt_delivery"],
            f"intraday {intra_qty} + delivery {deliv_qty} @ {price}", day)
        if deliv_qty:
            add(eid, oid, STT_BUY, deliv_value * c["stt_delivery"],
                f"delivery {deliv_qty} bought at avg {_q(deliv_value / deliv_qty)}", day)
        add(eid, oid, STAMP_BUY,
            intra_value * c["stamp_intraday"] + deliv_value * c["stamp_delivery"],
            f"intraday {intra_qty} + delivery {deliv_qty}", day)
        if deliv_qty and day not in dp_days:
            dp_days.add(day)
            dp_name = instrument_label or instrument_key or "instrument"
            add(eid, oid, DP, dp_total(c), f"depository, {dp_name} {day}", day,
                dp_key=(instrument_key or "", day))

    return rows


def pending_for_open_trade(executions, config: dict | None = None) -> Decimal:
    """Charges an open position will still owe that are not yet charged: STT (delivery buys) and
    stamp duty on the buy legs, both settled on the exit. Reported so cash is not silently over."""
    c = CONFIG if config is None else config
    lots = [{"qty": int(e["qty"]), "price": Decimal(str(e["price"]))}
            for e in executions if e["side"] == "BUY"]
    held = sum(l["qty"] for l in lots)
    for e in executions:
        if e["side"] != "SELL":
            continue
        left = int(e["qty"])
        while left > 0 and lots:
            take = min(left, lots[0]["qty"])
            lots[0]["qty"] -= take
            left -= take
            if lots[0]["qty"] == 0:
                lots.pop(0)
    value = sum(l["price"] * l["qty"] for l in lots)
    if held <= 0 or value <= D0:
        return D0
    return _q(value * (c["stt_delivery"] + c["stamp_delivery"]))
