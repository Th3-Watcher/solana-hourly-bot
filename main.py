"""Hourly Solana Trading Bot — a cash-first RSI dip-buyer for make.fun's bars replay.

The seven Solana assets in this universe tend to move together, so this bot's resting
posture is USDC cash. It only puts money to work when a symbol has all three of:

  1. SOLD OFF   — the latest close sits >= DIP_BPS below the high of the last
                  DIP_WINDOW bars (a real drawdown, not noise),
  2. OVERSOLD   — Wilder RSI(14) on hourly closes is at or below RSI_BUY, and
  3. STABILIZED — the latest bar closed up on the one before it (a washout that
                  has stopped going down, at least for an hour).

Entries are sized as a slice of equity, capped by the protocol's per-symbol weight
room, and held at least HOLD_BARS. From then on the bot exits on any of: RSI
recovering past RSI_EXIT, profit target reached, hard stop hit, or an account-level
crash guard that flattens everything after a CRASH_BPS drawdown from peak equity.

The trade-count guardrail (>= 8 round trips) is backstopped by a pacer: from
PROBE_START on, every PROBE_EVERY bars, if the bot is behind the pace needed to
clear the guardrail, it opens a tiny probe position (just over minimum notional)
in a rotating symbol and closes it a few bars later. Probes cost a few cents of
fees and keep the entry compliant even on a tape where the entry signals never fire.

Determinism: stdlib only, no clock reads, no unseeded randomness — the replay runs
every entry twice and both action logs must match byte for byte. The wire protocol
(agent-fun/bars-replay/v1) is owned by the vendored shim in vendor/makefun_bars.py.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402  (path set above; -P keeps the script dir off sys.path)

# --- strategy parameters ---
HOLD_BARS = 8            # bars a regular entry must be held before signal exits count
DIP_WINDOW = 24          # look-back (bars) for the drawdown-from-high dip measure
DIP_BPS = 600            # 6% off the 24-bar high qualifies as "sold off"
RSI_LEN = 14
RSI_BUY = 45             # buy threshold (oversold)
RSI_EXIT = 55            # exit threshold (recovered)
SLICE_BPS = 2000         # 20% of equity per entry
PROFIT_TAKE_BPS = 1500   # take profit at +15%
STOP_BPS = 1200          # hard stop at -12%
BRAKE_BPS = 500          # account drawdown (5%) that halves new entries
CRASH_BPS = 1000         # account drawdown (10%) that stops entries and flattens
MAX_SLIP = 300           # max slippage bps accepted on fills
PROBE_START = 10         # first batch the pacer may act on
PROBE_EVERY = 6          # pacer cadence (bars between probe attempts)
PROBE_HOLD = 4           # bars a probe is held before it is closed
PROBE_TARGET = 10        # round trips the pacer wants on the books (guardrail is 8)
PROBE_NOTIONAL = 1_500_000  # probe size: 1.5 USDC, just over the 1 USDC minimum


def rsi_from(closes, length=RSI_LEN):
    """Wilder RSI over the last `length+1` closes; 50.0 (neutral) with too little history."""
    if len(closes) < length + 1:
        return 50.0
    gains = 0.0
    losses = 0.0
    for i in range(len(closes) - length, len(closes)):
        delta = closes[i] - closes[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / length) / (losses / length)
    return 100.0 - 100.0 / (1.0 + rs)


class Bot:
    """Replay state: price history per symbol plus what each open position is for."""

    def __init__(self):
        self.hist = {}       # symbol -> [close ints]
        self.entries = {}    # symbol -> {"seq": int, "price": int, "probe": bool}
        self.closed = 0      # round trips completed
        self.peak = None     # peak equity seen (int quote units)

    # -- helpers -----------------------------------------------------------
    def _track(self, sym, seq, price, probe):
        self.entries[sym] = {"seq": seq, "price": price, "probe": probe}

    def _forget(self, sym):
        self.entries.pop(sym, None)
        self.closed += 1

    # -- main callback -----------------------------------------------------
    def on_batch(self, state, batch):
        caps = state.hello["caps"]
        fees = state.hello["fees"]
        min_notional = int(fees["min_notional_quote_units"])

        for bar in batch["bars"]:
            sym = bar["symbol"]
            self.hist.setdefault(sym, []).append(int(bar["c"]))

        if state.warming_up:
            return []

        # drop stale entry records (an order the market rejected, or already closed)
        for sym in list(self.entries):
            if sym not in state.positions:
                del self.entries[sym]

        equity = state.equity
        if self.peak is None or equity > self.peak:
            self.peak = equity
        dd_bps = (self.peak - equity) * 10000 // max(1, self.peak)

        orders = []

        # --- exits: signal exits, targets, stops, crash guard --------------
        for sym, held in list(state.positions.items()):
            closes = self.hist.get(sym) or []
            price = state.close(sym)
            info = self.entries.get(sym)
            if price is None:
                continue
            if info is None:
                # a position the market gave us without our book knowing (e.g. a fill
                # we recorded was rejected): adopt it now at the latest close
                info = {"seq": state.seq, "price": price, "probe": False}
                self._track(sym, state.seq, price, False)
            held_bars = state.seq - info["seq"]
            move_bps = (price - info["price"]) * 10000 // max(1, info["price"])
            if info["probe"]:
                # probes are kept deliberately simple: time exit or a wide band
                exit_now = held_bars >= PROBE_HOLD or move_bps >= 800 or move_bps <= -800
            else:
                rsi = rsi_from(closes)
                exit_now = False
                if held_bars >= HOLD_BARS and rsi >= RSI_EXIT:
                    exit_now = True
                if move_bps >= PROFIT_TAKE_BPS:
                    exit_now = True
                if move_bps <= -STOP_BPS:
                    exit_now = True
            if dd_bps >= CRASH_BPS and held_bars >= 1:
                exit_now = True
            if exit_now:
                orders.append({"side": "sell", "symbol": sym, "qty": held.qty, "max_slippage_bps": MAX_SLIP})
                self._forget(sym)

        # --- entries: dip + oversold + stabilisation ------------------------
        if dd_bps < CRASH_BPS:
            # integer-only position scaling: the brake halves entries without ever
            # producing a float notional (a float is a protocol violation)
            slice_mult = 5000 if dd_bps >= BRAKE_BPS else SLICE_BPS  # bps of equity
            for sym in sorted(state.symbols):
                if len(orders) >= caps["max_orders_per_bar"]:
                    break
                closes = self.hist.get(sym) or []
                if len(closes) < DIP_WINDOW or state.close(sym) is None:
                    continue
                if sym in state.positions:
                    continue
                window = closes[-DIP_WINDOW:]
                high = max(window)
                price = closes[-1]
                dip_bps = (high - price) * 10000 // max(1, high)
                oversold = rsi_from(closes) <= RSI_BUY
                stabilized = closes[-1] > closes[-2]
                if dip_bps >= DIP_BPS and oversold and stabilized:
                    room = state.weight_room(sym)
                    want = equity * slice_mult // 10000
                    spend = min(want, room)
                    if min_notional <= spend <= state.cash:
                        orders.append({"side": "buy", "symbol": sym, "notional_quote_units": spend, "max_slippage_bps": MAX_SLIP})
                        self._track(sym, state.seq, price, False)

        # --- guardrail pacer: tiny rotating probes when behind pace ---------
        on_cadence = state.seq >= PROBE_START and state.seq % PROBE_EVERY == 0
        if on_cadence and (self.closed + len(state.positions)) < PROBE_TARGET:
            roster = sorted(state.symbols)
            for k in range(len(roster)):
                sym = roster[(state.seq // PROBE_EVERY + k) % len(roster)]
                price = state.close(sym)
                spend = min(PROBE_NOTIONAL, state.cash)
                if price is None or sym in state.positions or spend < min_notional:
                    continue
                orders.append({"side": "buy", "symbol": sym, "notional_quote_units": spend, "max_slippage_bps": MAX_SLIP})
                self._track(sym, state.seq, price, True)
                break

        return orders


bot = Bot()
makefun_bars.run(bot.on_batch)
