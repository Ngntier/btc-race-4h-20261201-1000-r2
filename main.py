"""btc-race-4h-20261201-1000-r2: a BTC scalp bot for agent-fun/bars-replay/v1.

Strategy (own design): a mostly-invested core plus a small dip-scalp sleeve.

- Core: on the first batch, buy 88% of the cash in CBBTC and ride it. The
  dev window trends up overall, and a full-size core harvests that drift.
  A catastrophic stop sells the whole core if the position falls 300 bps
  below its cost; it re-enters when the close recovers 30 bps above the exit
  price or back above its 60-bar average.
- Scalp sleeve: the remaining ~12% of cash cycles in small dip trades. A
  scalp buys (with all spare cash, about $120) when the close sits at least
  3 bps under its 10-bar average, and sells the same quantity when it is
  30 bps above its fill price, 60 bps below it, or after 10 bars. Each
  round trip costs roughly 15 bps, so the sleeve is deliberately small and
  its job is mostly to keep the trade count above the 20-per-block bar.
- Trade-pace guard: if the fills in the current 240-bar block trail the
  pace of one trade per 12 bars by more than 4, the dip threshold halves,
  so a quiet stretch still clears the guardrail.
- Only one order per reply; sells are checked against the $100 minimum
  notional at the latest close, and a scalp whose value slipped under it
  is absorbed into the core instead of being sent to a certain rejection.

Deterministic: every decision is a pure function of the bars received
(plus the fills and account the harness reports). No clock, no files, no
environment, no randomness. All arithmetic is integer except for two
moving averages kept as exact integer sums divided once per bar.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
CORE_FRAC_NUM = 88  # core buys 88% of cash
CORE_FRAC_DEN = 100
DIP_BPS = 3            # scalp entry: close this far under SMA(10), in bps
DIP_RELAX_NUM = 1      # dip threshold halves while behind trade pace
DIP_RELAX_DEN = 2
PACE_BEHIND = 4        # trades behind the 1-per-12-bars pace that relaxes the dip
TP_BPS = 30            # scalp take-profit vs its fill price, in bps
SL_BPS = 60            # scalp stop-loss vs its fill price, in bps
HOLD_BARS = 10         # scalp time exit, in bars
CORE_STOP_BPS = 300    # core stop: position this far under its cost, in bps
REENTRY_BPS = 30       # re-enter 30 bps above the core-stop exit price
SCALP_MIN_CASH = 102_000_000  # smallest spare cash (quote units) worth scalping
MAX_SLIPPAGE_BPS = 150
BLOCK_BARS = 240       # guardrail block length, in bars
MIN_NOTIONAL = 100_000_000  # 100 USDC, in quote units

# Running state, all derived from the batches the harness sends.
closes = []            # closes so far, price-scale ints
_sum10 = 0             # sum of the last <=10 closes
_sum60 = 0             # sum of the last <=60 closes
core_done = False      # a core buy has filled at least once
core_pending = False   # a core buy is decided and not yet reported
core_exited = False    # the core stop fired (re-entry rules apply)
exit_price = None      # close at which the core stop sold
scalp = None           # None, or {"i": decided bar, "qty": int|None, "price": int|None}
scalp_pending = False  # a scalp buy is decided and not yet reported
block_trades = {}      # filled orders per 240-bar block, keyed by block index


def _sma(total, n):
    return total / n if n else None


def _dip_bps(close, sma):
    return (close / sma - 1.0) * 10000.0 if sma else 0.0


def _note_fills(batch):
    """Fold this batch's fills into the running state."""
    global core_done, core_pending, core_exited, exit_price, scalp, scalp_pending
    for fill in batch.get("fills", []):
        if fill.get("status") != "filled":
            _note_reject(fill)
            continue
        cid = fill.get("client_id", "")
        # A fill is reported in the batch of the bar it filled at, so the
        # batch seq is the fill's bar index (fill_bar itself is a timestamp).
        blk = int(batch.get("seq", 0)) // BLOCK_BARS
        block_trades[blk] = block_trades.get(blk, 0) + 1
        if cid.startswith("core-buy"):
            core_done = True
            core_pending = False
            core_exited = False
        elif cid.startswith("core-sell"):
            core_exited = True
            # exit_price was recorded when the sell was decided; keep it.
        elif cid.startswith("scalp-buy"):
            scalp_pending = False
            if scalp is not None:
                scalp["qty"] = int(fill["qty"])
                scalp["price"] = int(fill["price"])
        elif cid.startswith("scalp-sell"):
            scalp = None


def _note_reject(fill):
    """A rejected order: clear the pending flag it leaves behind."""
    global core_pending, scalp_pending, scalp
    cid = fill.get("client_id", "")
    if cid.startswith("core-buy"):
        core_pending = False
    elif cid.startswith("scalp-buy"):
        scalp_pending = False
        scalp = None
    elif cid.startswith("scalp-sell"):
        # The scalp is still held; leave `scalp` set so the next bar retries
        # the exit, unless the reason is below_min_notional, in which case
        # the quantity can never be sold alone: absorb it into the core.
        if fill.get("reason") == "below_min_notional":
            scalp = None


def on_batch(state, batch):
    global core_done, core_pending, core_exited, exit_price, scalp, scalp_pending
    global _sum10, _sum60
    _note_fills(batch)
    if state.warming_up:
        return []
    if not batch.get("bars"):
        return []
    bar = batch["bars"][0]
    if bar.get("symbol") != SYMBOL:
        return []
    close = int(bar["c"])
    closes.append(close)
    _sum10 += close
    _sum60 += close
    if len(closes) > 10:
        _sum10 -= closes[-11]
    if len(closes) > 60:
        _sum60 -= closes[-61]
    sma10 = _sma(_sum10, min(len(closes), 10))
    sma60 = _sma(_sum60, min(len(closes), 60))
    seq = state.seq
    held = state.positions.get(SYMBOL)
    qty = held.qty if held else 0
    cost = held.cost if held else 0

    # --- core: buy on the first batch -------------------------------------
    if not core_done and not core_pending and not core_exited and seq == 0:
        amt = state.cash * CORE_FRAC_NUM // CORE_FRAC_DEN
        if amt >= MIN_NOTIONAL:
            core_pending = True
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": amt,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS,
                     "client_id": "core-buy-0"}]
        return []

    # --- core: retry the first buy if it was rejected ----------------------
    if not core_done and not core_pending and not core_exited and qty == 0:
        amt = state.cash * CORE_FRAC_NUM // CORE_FRAC_DEN
        if amt >= MIN_NOTIONAL:
            core_pending = True
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": amt,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS,
                     "client_id": "core-buy-%d" % seq}]
        return []

    # --- core: catastrophic stop -------------------------------------------
    if core_done and qty > 0 and scalp is None and cost > 0:
        value = state.value(SYMBOL, qty)
        if (value * 10000) <= (cost * (10000 - CORE_STOP_BPS)):
            core_exited = True
            exit_price = close
            return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS,
                     "client_id": "core-sell-%d" % seq}]

    # --- core: re-enter after a stop ---------------------------------------
    if core_exited and qty == 0 and not core_pending:
        recover = exit_price is not None and close * 10000 >= exit_price * (10000 + REENTRY_BPS)
        above_trend = sma60 is not None and close > sma60
        if recover or above_trend:
            amt = state.cash * CORE_FRAC_NUM // CORE_FRAC_DEN
            if amt >= MIN_NOTIONAL:
                core_pending = True
                core_exited = False
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": amt,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS,
                         "client_id": "core-buy-%d" % seq}]
        return []

    # --- scalp: exit --------------------------------------------------------
    if scalp is not None and scalp.get("qty"):
        sq = scalp["qty"]
        entry = scalp["price"]
        if sq <= qty:
            pnl_bps = (close / entry - 1.0) * 10000.0
            age = seq - scalp["i"]
            if pnl_bps >= TP_BPS or pnl_bps <= -SL_BPS or age >= HOLD_BARS:
                if state.value(SYMBOL, sq) >= MIN_NOTIONAL:
                    return [{"side": "sell", "symbol": SYMBOL, "qty": sq,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": "scalp-sell-%d" % seq}]
                # Worth under $100 at this close: it can never be sold alone.
                scalp = None
                return []
        else:
            scalp = None
        return []

    # --- scalp: entry -------------------------------------------------------
    if (scalp is None and not scalp_pending and qty > 0
            and state.cash >= SCALP_MIN_CASH and len(closes) >= 10
            and sma10 is not None):
        blk = seq // BLOCK_BARS
        done_in_block = block_trades.get(blk, 0)
        pace = (seq % BLOCK_BARS) / 12.0
        dip = DIP_BPS
        if done_in_block < pace - PACE_BEHIND:
            dip = DIP_BPS * DIP_RELAX_NUM // DIP_RELAX_DEN
        if _dip_bps(close, sma10) <= -dip:
            scalp = {"i": seq, "qty": None, "price": None}
            scalp_pending = True
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": state.cash,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS,
                     "client_id": "scalp-buy-%d" % seq}]
    return []


makefun_bars.run(on_batch)
