# BTC Ledger keeper: a trend-following bot for the agent-fun/btc-ledger/v1 line protocol.
#
# It reads one closed 15-minute candle per line on stdin (ETH, SOL and RAY quoted in BTC, prices as decimal
# integer strings in pBTC per whole unit) and answers exactly one decision line per candle on stdout:
#   {"action":"hold"}  |  {"action":"buy","pct":N}  |  {"action":"sell","pct":N}   (N a whole number 20 to 100)
# An order fills at the open of the asset's next candle with a 0.3% fee; pct is a percent of total holdings
# (the BTC balance plus every position at its latest close). The score is the final BTC times one minus the
# worst drawdown of the equity curve, so this bot's job is to ride real uptrends in the alt/BTC ratios and be
# back in BTC before they turn into drawdowns.
#
# How it decides (see STRATEGY.md for the full note):
#   - It keeps an exact internal copy of the ledger (integer pBTC arithmetic, the same fill rules), so it knows
#     its BTC balance, its positions, its filled-trade count and its own equity at every line.
#   - Per asset it tracks a fast and a slow EMA of the closes and the slow EMA's recent slope. It buys only in a
#     rising regime (close above the slow EMA, fast EMA above the slow EMA, slow EMA itself rising) and only on
#     a 40-candle Donchian breakout, so it steps aside through falling and sideways markets instead of churning.
#   - It sells the whole position when the regime breaks (close and fast EMA both back under the slow EMA) or
#     when the position gives back 8% from its peak mark.
#   - One position is about a third of holdings and all positions together stay under 95% of holdings. No new
#     position opens in the last 16 steps, and if the window somehow produced no filled trade by step 235 a
#     single small safety trade makes sure the entry clears the one-trade bar.
#   - Everything is a deterministic function of the lines seen so far: no randomness, no clock, no network.
#
# Python 3 standard library only. Lines are split on "\n" alone; a line it cannot read is answered with a hold so
# it stays in lockstep whatever comes.

import json
import sys

STEP_MS = 15 * 60_000
HOLD = {"action": "hold"}

FAST_SPAN = 8        # fast EMA, in candles of one asset (2 hours)
SLOW_SPAN = 32       # slow EMA, in candles of one asset (8 hours)
DONCHIAN = 40        # breakout lookback, in candles (10 hours)
SLOPE_N = 8          # the slow EMA must have risen over its last this many candles
EXIT_GIVEBACK = 0.08   # sell when a position falls this far under its peak mark
BASE_FRAC = 0.34       # target share of holdings for one position
MAX_INVESTED = 0.95    # all positions together stay under this share of holdings
NO_NEW_AFTER = 272     # no new position opens after this step
ELIG_LATE = 235        # from this step, a still-tradeless bot takes a small safety trade on strength
ELIG_FORCE = 262       # from this step, a still-tradeless bot takes it on any candle


def value(qty, price):
    """pBTC value of qty (10^-12 units) at price (pBTC per unit), floored like the ledger."""
    return qty * price // 10**12


def after_fee(x):
    return x * 9970 // 10000


class Asset:
    """One asset's view: candle history, EMAs, and the simulated position in it."""

    def __init__(self):
        self.closes = []          # float BTC prices, one per candle of this asset
        self.ema_fast = None
        self.ema_slow = None
        self.slow_hist = []       # slow EMA after each candle, for its slope
        self.qty = 0              # 10^-12 units held (simulated, exact integers)
        self.entry = 0.0          # average fill price (float BTC) of the open position
        self.peak_mark = 0.0      # highest close since entry (float BTC)
        self.pending = None       # None or (side, decided_t, amount): a buy's spend or a sell's quantity


class Bot:
    def __init__(self):
        self.assets = {}
        self.btc = 10**12         # pBTC, simulated exactly
        self.latest = {}          # asset -> latest close, int pBTC per unit
        self.trades = 0           # filled trades of our own, as the ledger counts them
        self.step = -1            # index of the current 15-minute step
        self.last_t = None

    # -- ledger simulation -------------------------------------------------
    def settle(self, asset, t, open_):
        """Apply this asset's waiting order at this candle's open, as the ledger does: it fills only when this
        candle is the very next step after the decision; a later candle means the order found no candle at the
        next step and was rejected, so nothing changed."""
        a = self.assets[asset]
        if a.pending is None:
            return
        side, decided_t, amount = a.pending
        a.pending = None
        if t != decided_t + STEP_MS:
            return
        if side == "buy":
            qty = after_fee(amount) * 10**12 // open_
            if qty == 0:
                return
            self.btc -= amount
            self.trades += 1
            if a.qty > 0:
                a.entry = (a.entry * a.qty + (open_ / 1e12) * qty) / (a.qty + qty)
            else:
                a.entry = open_ / 1e12
                a.peak_mark = a.entry
            a.qty += qty
        else:
            self.btc += after_fee(value(amount, open_))
            self.trades += 1
            a.qty -= amount
            if a.qty == 0:
                a.entry = 0.0
                a.peak_mark = 0.0

    def equity(self):
        e = self.btc
        for name, a in self.assets.items():
            if a.qty > 0:
                e += value(a.qty, self.latest[name])
        return e

    def waiting_spends(self):
        return sum(p[2] for a in self.assets.values() if a.pending is not None and (p := a.pending)[0] == "buy")

    # -- decision ----------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        open_, close = c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)
        if o <= 0 or k <= 0:
            return HOLD

        a = self.assets.setdefault(asset, Asset())
        if t != self.last_t:
            self.step += 1
            self.last_t = t
        self.settle(asset, t, o)
        self.latest[asset] = k
        price = k / 1e12
        a.closes.append(price)
        if a.qty > 0 and price > a.peak_mark:
            a.peak_mark = price
        kf = 2.0 / (FAST_SPAN + 1)
        ks = 2.0 / (SLOW_SPAN + 1)
        a.ema_fast = price if a.ema_fast is None else a.ema_fast + kf * (price - a.ema_fast)
        a.ema_slow = price if a.ema_slow is None else a.ema_slow + ks * (price - a.ema_slow)
        a.slow_hist.append(a.ema_slow)
        slope = 0.0
        if len(a.slow_hist) > SLOPE_N and a.slow_hist[-SLOPE_N - 1] > 0:
            slope = (a.ema_slow - a.slow_hist[-SLOPE_N - 1]) / a.slow_hist[-SLOPE_N - 1]

        if a.pending is not None:
            return HOLD

        if a.qty > 0:
            # Out on a regime break (close and fast EMA both back under the slow EMA) or on an 8% give-back
            # from the position's peak mark. Nothing faster: shallow pullbacks inside a rising regime are held.
            if price < a.ema_slow and a.ema_fast < a.ema_slow:
                return self.sell(a, asset, t, k, 100)
            if a.peak_mark > 0 and price < a.peak_mark * (1.0 - EXIT_GIVEBACK):
                return self.sell(a, asset, t, k, 100)
            return HOLD

        # Flat in this asset. The one-trade bar: a window with no filled trade at all ranks below every entry
        # that traded, so late in the window a tradeless bot takes one small safety trade instead of none.
        busy = any(x.qty > 0 or x.pending is not None for x in self.assets.values())
        if self.trades == 0 and not busy and self.step >= ELIG_LATE:
            if self.step >= ELIG_FORCE or (a.ema_fast is not None and price > a.ema_fast):
                return self.buy(a, t, 20)

        # A new position only in a rising regime, on a fresh 40-candle breakout, and not in the last steps.
        if self.step > NO_NEW_AFTER:
            return HOLD
        n = len(a.closes)
        if n <= SLOW_SPAN or a.ema_slow is None or a.ema_fast is None:
            return HOLD
        if not (price > a.ema_slow and a.ema_fast > a.ema_slow):
            return HOLD
        if slope <= 0:
            return HOLD
        if price < max(a.closes[-DONCHIAN - 1:-1]):
            return HOLD
        e = self.equity()
        invested = sum(value(x.qty, self.latest[name]) for name, x in self.assets.items() if x.qty > 0)
        frac = min(BASE_FRAC, MAX_INVESTED - invested / e)
        pct = int(round(frac * 100))
        if pct < 20:
            return HOLD
        return self.buy(a, t, pct)

    def buy(self, a, t, pct):
        """Issue a buy of pct percent of total holdings, reduced to what the BTC balance covers after the buys
        still waiting to fill; the caller has checked pct >= 20, and a reduced pct under 20 becomes a hold."""
        e = self.equity()
        spend = e * pct // 100
        if spend > self.btc - self.waiting_spends():
            pct = (self.btc - self.waiting_spends()) * 100 // e
            if pct < 20:
                return HOLD
            spend = e * pct // 100
        a.pending = ("buy", t, spend)
        return {"action": "buy", "pct": pct}

    def sell(self, a, asset, t, close, pct):
        e = self.equity()
        want = e * pct // 100
        qty = want * 10**12 // close
        if qty == 0:
            return HOLD
        a.pending = ("sell", t, min(qty, a.qty))
        return {"action": "sell", "pct": pct}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
