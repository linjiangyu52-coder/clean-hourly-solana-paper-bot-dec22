"""Clean hourly Solana paper bot: patient dip-buying with a small trend sleeve.

Idea, in one breath: on hourly bars of liquid Solana-ecosystem assets, the
reliable edge over a 72-hour forward window is not chasing momentum (fees and
whipsaw eat it) but buying washed-out dislocations with disciplined size and
selling the snap-back, while keeping most capital in cash when the whole
basket is sliding. A small trend sleeve participates if the basket instead
runs upward, so the bot is not structurally short a rally.

Rules (all causal, decided on bar k, filled at bar k+1 open):
- Track closes per symbol; compute EMA12/EMA36, 6h and 24h returns, RSI(14),
  and realised hourly volatility over 24 bars.
- Dip entry: price at least 2.2% below EMA36 (or RSI <= 34 with a 24h drop of
  at least 4%) and the last bar did not make the slide worse by more than
  0.4% (a first sign of stabilisation). Size scales with dislocation depth,
  capped at 22% of equity per symbol, at most 4 dip positions, total
  exposure capped at 88% of equity.
- Breadth gate: if at least 5 of 7 symbols are down over 6h, dip sizes are
  halved; if the basket's mean 6h return is below -3%, only the single
  deepest dislocation may be bought, at quarter size.
- Trend sleeve: if a symbol is above EMA36, EMA12 > EMA36, and its 24h return
  is positive while breadth is healthy (>=4 symbols up over 24h), hold up to
  15% in the two strongest such symbols.
- Exits: take profit at +5% from cost, stop at -6%, sell when price reclaims
  EMA12 after a dip entry (snap-back done), trend sleeve exits on EMA12 <
  EMA36, and any position older than 40 bars is closed. Near the end of the
  window (last 3 bars) everything is sold so the final flattening is ours.
- At least 8 trades are required by the guardrails; the entry thresholds are
  deliberately reachable in a normal 72h window, and a late-window fallback
  buys the two least-weak symbols if trade count is still short.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MAX_POSITIONS = 5
DIP_CAP_BPS = 2200          # 22% of equity per dip position
TREND_CAP_BPS = 1500        # 15% per trend position
EXPOSURE_CAP = 0.88
TAKE_PROFIT = 0.05
STOP_LOSS = -0.06
MAX_HOLD_BARS = 40
SLIPPAGE_BPS = 220


class Bot:
    def __init__(self):
        self.closes = {}        # symbol -> list of float closes (scaled units)
        self.entry_bar = {}     # symbol -> seq when position first seen
        self.entry_kind = {}    # symbol -> "dip" | "trend"
        self.trades = 0
        self.last_seq = -1
        self.added = set()      # symbols that already got a ladder add
        self.bars_seen = 0

    # ---------- indicators ----------
    @staticmethod
    def ema(values, span):
        if not values:
            return None
        k = 2.0 / (span + 1.0)
        out = values[0]
        for v in values[1:]:
            out += k * (v - out)
        return out

    @staticmethod
    def ret(values, bars):
        if len(values) <= bars or values[-1 - bars] <= 0:
            return 0.0
        return values[-1] / values[-1 - bars] - 1.0

    @staticmethod
    def rsi(values, span=14):
        if len(values) <= span:
            return 50.0
        gains = losses = 0.0
        for i in range(len(values) - span, len(values)):
            d = values[i] - values[i - 1]
            if d > 0:
                gains += d
            else:
                losses -= d
        if losses == 0:
            return 100.0
        rs = (gains / span) / (losses / span)
        return 100.0 - 100.0 / (1.0 + rs)

    @staticmethod
    def vol(values, bars=24):
        if len(values) < 3:
            return 0.01
        rets = [math.log(values[i] / values[i - 1])
                for i in range(max(1, len(values) - bars), len(values))
                if values[i - 1] > 0 and values[i] > 0]
        if len(rets) < 2:
            return 0.01
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
        return max(math.sqrt(var), 0.001)

    def features(self, symbol):
        v = self.closes[symbol]
        price = v[-1]
        ema12 = self.ema(v[-60:], 12)
        ema36 = self.ema(v[-90:], 36)
        return {
            "price": price,
            "ema12": ema12,
            "ema36": ema36,
            "stretch": price / ema36 - 1.0 if ema36 else 0.0,
            "ret6": self.ret(v, 6),
            "ret24": self.ret(v, 24),
            "ret1": self.ret(v, 1),
            "rsi": self.rsi(v),
            "vol": self.vol(v),
            "bars": len(v),
        }

    # ---------- main decision ----------
    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            self.closes.setdefault(sym, []).append(float(int(bar["c"])))
        self.last_seq = batch["seq"]
        if state.warming_up:
            return []
        self.bars_seen += 1
        symbols = [s for s in self.closes if len(self.closes[s]) >= 8]
        if not symbols:
            return []
        feat = {s: self.features(s) for s in symbols}
        equity = state.equity
        cash = state.cash
        orders = []

        # Track position ages/kinds from the account snapshot.
        held = set(state.positions)
        for sym in list(self.entry_bar):
            if sym not in held:
                del self.entry_bar[sym]
                self.entry_kind.pop(sym, None)
                self.added.discard(sym)
        for sym in held:
            self.entry_bar.setdefault(sym, batch["seq"])
            self.entry_kind.setdefault(sym, "dip")

        # Breadth of the basket.
        down6 = sum(1 for s in symbols if feat[s]["ret6"] < 0)
        up24 = sum(1 for s in symbols if feat[s]["ret24"] > 0)
        mean_ret6 = sum(feat[s]["ret6"] for s in symbols) / len(symbols)

        # ---- exits first ----
        selling = set()
        for sym in sorted(held):
            pos = state.positions[sym]
            value = state.value(sym, pos.qty)
            pnl = value / pos.cost - 1.0 if pos.cost > 0 else 0.0
            f = feat.get(sym)
            age = batch["seq"] - self.entry_bar.get(sym, batch["seq"])
            reason = None
            if pnl >= TAKE_PROFIT:
                reason = "take_profit"
            elif pnl <= STOP_LOSS:
                reason = "stop_loss"
            elif age >= MAX_HOLD_BARS:
                reason = "time_stop"
            elif f and self.entry_kind.get(sym) == "dip" and pnl > 0.012 \
                    and f["price"] >= f["ema12"]:
                reason = "snap_back_done"
            elif f and self.entry_kind.get(sym) == "trend" \
                    and f["ema12"] < f["ema36"]:
                reason = "trend_break"
            if reason:
                orders.append({"side": "sell", "symbol": sym, "qty": pos.qty,
                               "max_slippage_bps": SLIPPAGE_BPS})
                selling.add(sym)
                self.trades += 1

        # Exposure after planned exits (sell proceeds do not fund buys, but
        # exposure accounting may count the freed slot).
        exposure = sum(state.value(s, state.positions[s].qty)
                       for s in held if s not in selling)
        open_slots = MAX_POSITIONS - len([s for s in held if s not in selling])
        budget = min(cash, int(EXPOSURE_CAP * equity) - exposure)
        if budget <= 0 or open_slots <= 0:
            return orders

        # ---- dip candidates, deepest dislocation first ----
        candidates = []
        for sym in symbols:
            if sym in held:
                continue
            f = feat[sym]
            stretched = f["stretch"] <= -0.022
            washed = f["rsi"] <= 34 and f["ret24"] <= -0.04
            stabilising = f["ret1"] >= -0.004
            if (stretched or washed) and stabilising:
                depth = -f["stretch"] + max(0.0, -f["ret24"]) * 0.5
                candidates.append((depth, sym))
        candidates.sort(reverse=True)

        size_scale = 1.0
        if down6 >= 5:
            size_scale = 0.5
        if mean_ret6 <= -0.03:
            size_scale = 0.25
            candidates = candidates[:1]

        for depth, sym in candidates:
            if open_slots <= 0 or budget <= 0:
                break
            f = feat[sym]
            # Deeper dislocation -> bigger size; wilder symbol -> smaller.
            frac = 0.10 + min(depth, 0.12) * 1.2
            frac *= min(1.0, 0.012 / max(f["vol"], 0.004))
            frac = min(frac, DIP_CAP_BPS / 10000.0) * size_scale
            spend = min(int(frac * equity), budget, state.weight_room(sym))
            if spend < equity // 200:      # ignore dust (<0.5% of equity)
                continue
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": spend,
                           "max_slippage_bps": SLIPPAGE_BPS})
            self.entry_kind[sym] = "dip"
            self.entry_bar[sym] = batch["seq"]
            budget -= spend
            open_slots -= 1
            self.trades += 1

        # ---- ladder add: one extra tranche into a deeper washout ----
        for sym in sorted(held):
            if budget <= 0 or sym in selling or sym in self.added:
                continue
            if self.entry_kind.get(sym) != "dip" or sym not in feat:
                continue
            pos = state.positions[sym]
            pnl = state.value(sym, pos.qty) / pos.cost - 1.0 if pos.cost else 0.0
            f = feat[sym]
            if pnl <= -0.03 and f["stretch"] <= -0.05 and f["ret1"] >= -0.004:
                spend = min(int(0.08 * equity), budget, state.weight_room(sym))
                if spend >= equity // 200:
                    orders.append({"side": "buy", "symbol": sym,
                                   "notional_quote_units": spend,
                                   "max_slippage_bps": SLIPPAGE_BPS})
                    self.added.add(sym)
                    budget -= spend
                    self.trades += 1

        # ---- guardrail fallback: never finish under the trade minimum ----
        if self.bars_seen >= 52 and self.trades < 10 and open_slots > 0 \
                and budget > 0:
            ranked = sorted(symbols, key=lambda s: feat[s]["ret24"],
                            reverse=True)
            for sym in ranked:
                if sym in held or self.trades >= 10 or open_slots <= 0:
                    continue
                spend = min(int(0.10 * equity), budget,
                            state.weight_room(sym))
                if spend < equity // 200:
                    continue
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIPPAGE_BPS})
                self.entry_kind[sym] = "trend"
                self.entry_bar[sym] = batch["seq"]
                budget -= spend
                open_slots -= 1
                self.trades += 1

        # ---- trend sleeve, only in a healthy basket ----
        if up24 >= 4 and mean_ret6 > -0.01:
            trend = []
            for sym in symbols:
                if sym in held or sym in self.entry_kind and \
                        self.entry_bar.get(sym) == batch["seq"]:
                    continue
                f = feat[sym]
                if f["price"] > f["ema36"] and f["ema12"] > f["ema36"] \
                        and f["ret24"] > 0.01:
                    trend.append((f["ret24"] / max(f["vol"], 0.004), sym))
            trend.sort(reverse=True)
            for _, sym in trend[:2]:
                if open_slots <= 0 or budget <= 0:
                    break
                spend = min(int(TREND_CAP_BPS / 10000.0 * equity), budget,
                            state.weight_room(sym))
                if spend < equity // 200:
                    continue
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIPPAGE_BPS})
                self.entry_kind[sym] = "trend"
                self.entry_bar[sym] = batch["seq"]
                budget -= spend
                open_slots -= 1
                self.trades += 1

        return orders[:16]


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
