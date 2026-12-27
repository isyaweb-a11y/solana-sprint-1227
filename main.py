"""Solana 1H paper sprint bot: regime-timed relative strength with dip layers.

The harness says hello, then sends one batch per hourly bar; this bot answers
each batch with orders decided only from bars already seen. Deterministic: no
clock, no environment, no randomness, so two runs produce identical orders.

Idea, in one paragraph: an equal-weight index of the universe sets the market
regime once a day (every 24 bars, starting at bar 6). A strong uptrend holds
the four strongest symbols at 23% each, a mild uptrend four at 21%, a neutral
tape three at 17%, and a downtrend holds no trend positions at all, which is
how it tries to beat the equal-weight buy-and-hold baseline: near-full
exposure concentrated in the leaders when the tape rises, mostly cash when it
falls. Between the daily rebalances it only adds a dip layer when a held name
falls another 2% below its last buy (buy-the-dip, layered, capped at three
layers and the 25% weight cap), or opens a small deep-dip position after a
7% drawdown from the 18-bar high that has started to bounce. Exits are a 6%
stop, a 4% trailing stop once a position has been up 5%, and quick exits for
the dip sleeve. A pace-keeping fallback guarantees activity: if filled trades
lag one-per-week-of-bars pace toward eight trades, it buys a 5% probe in the
strongest symbol, loosening until the trade count is safe, so the bot never
sits at zero trades in a quiet or one-way market.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

EPOCH_BARS = 24
FIRST_EPOCH = 6
MAX_WEIGHT = 0.23
LAYER_GAP = 0.02
LAYER_SIZE = 0.08
DEEP_DD = -0.07
DEEP_SIZE = 0.09
PROBE_SIZE = 0.05
SLIPPAGE_BPS = 300
PROBE_SLIPPAGE_BPS = 600


def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1.0 - k)
    return out


class Bot:
    def __init__(self):
        self.history = {}
        self.base = {}
        self.index = []
        self.meta = {}
        self.cooldown_until = {}
        self.filled = 0
        self.symbols = []

    def features(self, symbol):
        h = self.history[symbol]
        c = h[-1]

        def mom(n):
            return c / h[-1 - n] - 1.0 if len(h) > n else 0.0

        e6 = ema(h[-30:], 6)
        e18 = ema(h[-40:], 18)
        rets = [h[i] / h[i - 1] - 1.0 for i in range(max(1, len(h) - 14), len(h))]
        gains = sum(max(r, 0.0) for r in rets)
        losses = sum(max(-r, 0.0) for r in rets)
        rsi = 100.0 if losses == 0 else 100.0 - 100.0 / (1.0 + gains / losses)
        return {
            "c": c,
            "e6": e6,
            "e18": e18,
            "mom6": mom(6),
            "mom12": mom(12),
            "mom24": mom(24),
            "dd": c / max(h[-18:]) - 1.0,
            "ret1": c / h[-2] - 1.0 if len(h) > 1 else 0.0,
            "rsi": rsi,
        }

    def regime(self, feats):
        ie6 = ema(self.index[-30:], 6)
        ie18 = ema(self.index[-40:], 18)
        imom6 = self.index[-1] / self.index[-7] - 1.0 if len(self.index) > 6 else 0.0
        imom12 = self.index[-1] / self.index[-13] - 1.0 if len(self.index) > 12 else imom6
        breadth = sum(1 for s in feats if feats[s]["e6"] > feats[s]["e18"]) / len(feats)
        if ie6 > ie18 and imom12 > 0.006 and breadth >= 0.4:
            return 4, 0.23
        if ie6 > ie18 and imom6 > 0:
            return 4, 0.21
        if imom12 > -0.006 and breadth >= 0.3:
            return 3, 0.17
        return 0, 0.0

    def on_hello(self, state):
        self.symbols = [s["symbol"] for s in state.hello["symbols"]]

    def on_batch(self, state, batch):
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled" and not str(fill.get("client_id", "")).startswith("_"):
                self.filled += 1
        seen = {b["symbol"]: int(b["c"]) for b in batch.get("bars", [])}
        for s in self.symbols:
            if s in seen:
                self.history.setdefault(s, []).append(float(seen[s]))
                self.base.setdefault(s, float(seen[s]))
            elif s in self.history and self.history[s]:
                self.history[s].append(self.history[s][-1])
        priced = [s for s in self.symbols if self.history.get(s)]
        if not priced:
            return []
        self.index.append(sum(self.history[s][-1] / self.base[s] for s in priced) / len(priced))
        seq = state.seq - state.warmup_bars
        if seq < 3 or state.warming_up:
            return []
        feats = {s: self.features(s) for s in priced}
        for s in priced:
            f = feats[s]
            f["score"] = f["mom12"] * 2 + f["mom24"] + f["mom6"] + (0.01 if f["e6"] > f["e18"] else -0.01)
        ranked = sorted(priced, key=lambda s: feats[s]["score"], reverse=True)
        k, weight = self.regime(feats)
        equity = float(state.equity)
        cash_room = float(state.cash)
        orders = []
        sells = set()

        def buy(symbol, want, bps=SLIPPAGE_BPS):
            nonlocal cash_room
            held_value = (
                float(state.value(symbol, state.positions[symbol].qty))
                if symbol in state.positions else 0.0
            )
            room = min(want, float(state.weight_room(symbol)),
                       MAX_WEIGHT * equity - held_value, cash_room * 0.98)
            if room < 50_000_000:  # $50 in micro-USDC; min notional is $1
                return 0.0
            orders.append(
                {"side": "buy", "symbol": symbol,
                 "notional_quote_units": int(room), "max_slippage_bps": bps}
            )
            cash_room -= room
            return room

        def sell_all(symbol):
            qty = state.positions[symbol].qty
            orders.append(
                {"side": "sell", "symbol": symbol, "qty": qty,
                 "max_slippage_bps": SLIPPAGE_BPS}
            )
            sells.add(symbol)

        # Risk exits, checked every bar.
        for s, holding in list(state.positions.items()):
            if s not in feats:
                continue
            m = self.meta.setdefault(
                s, {"start": seq, "peak": -9.0, "layers": 1, "last_buy": feats[s]["c"], "kind": "trend"}
            )
            value = float(state.value(s, holding.qty))
            pnl = value / holding.cost - 1.0 if holding.cost else 0.0
            m["peak"] = max(m["peak"], pnl)
            age = seq - m["start"]
            leave = False
            if m["kind"] == "deep":
                leave = pnl >= 0.025 or pnl <= -0.03 or age >= 18
            elif pnl <= -0.06:
                leave = True
            elif m["peak"] >= 0.05 and pnl <= m["peak"] - 0.04:
                leave = True
            elif m["kind"] == "probe" and age >= 16 and pnl < 0.005:
                leave = True
            if leave:
                sell_all(s)
                self.cooldown_until[s] = seq + 10
                self.meta.pop(s, None)

        held = set(state.positions) - sells
        is_epoch = seq >= FIRST_EPOCH and (seq - FIRST_EPOCH) % EPOCH_BARS == 0
        if is_epoch:
            sticky = [s for s in ranked[:5] if s in held and self.meta.get(s, {}).get("kind") != "deep"]
            target = []
            for s in sticky + ranked:
                if len(target) >= k:
                    break
                if s not in target and feats[s]["mom12"] > -0.035:
                    target.append(s)
            for s in list(held):
                if s not in target and self.meta.get(s, {}).get("kind") in ("trend", "probe"):
                    sell_all(s)
                    held.discard(s)
                    self.meta.pop(s, None)
                    self.cooldown_until[s] = seq + 6
            for s in target:
                cur = float(state.value(s, state.positions[s].qty)) if s in held else 0.0
                if cur >= weight * equity - 0.05 * equity:
                    continue
                if buy(s, weight * equity - cur):
                    if s in held:
                        self.meta[s]["layers"] += 1
                        self.meta[s]["last_buy"] = feats[s]["c"]
                    else:
                        held.add(s)
                        self.meta[s] = {"start": seq, "peak": -9.0, "layers": 1,
                                        "last_buy": feats[s]["c"], "kind": "trend"}
        else:
            # Dip layers on held trend names, one add per bar.
            if k >= 2:
                for s in ranked:
                    if s not in held:
                        continue
                    m = self.meta.get(s)
                    if not m or m["kind"] != "trend" or m["layers"] >= 3:
                        continue
                    if feats[s]["c"] <= m["last_buy"] * (1.0 - LAYER_GAP) and feats[s]["ret1"] > -0.01:
                        if buy(s, LAYER_SIZE * equity):
                            m["layers"] += 1
                            m["last_buy"] = feats[s]["c"]
                        break
            # Deep-dip sleeve when the regime is not strongly up.
            if k < 3:
                for s in ranked:
                    f = feats[s]
                    if s in held or seq < self.cooldown_until.get(s, -1):
                        continue
                    if f["dd"] <= DEEP_DD and f["ret1"] > 0.003 and f["rsi"] < 42:
                        if buy(s, DEEP_SIZE * equity):
                            held.add(s)
                            self.meta[s] = {"start": seq, "peak": -9.0, "layers": 1,
                                            "last_buy": f["c"], "kind": "deep"}
                        break

        # Anti-zero-trade pace fallback: reach eight filled trades by about
        # bar 53, and keep probing (loosening) until the count is safe.
        desired = 0 if seq < 4 else min(8, 1 + (seq - 4) // 7)
        if self.filled + len(orders) < desired:
            placed = False
            for s in ranked:
                if s in sells:
                    continue
                if s not in held and len(held) >= 5:
                    continue
                if buy(s, PROBE_SIZE * equity, bps=PROBE_SLIPPAGE_BPS):
                    placed = True
                    if s not in held:
                        held.add(s)
                        self.meta[s] = {"start": seq, "peak": -9.0, "layers": 1,
                                        "last_buy": feats[s]["c"], "kind": "probe"}
                    break
            if not placed and state.positions:
                s = min(state.positions, key=lambda x: state.value(x, state.positions[x].qty))
                if s not in sells:
                    qty = state.positions[s].qty // 2
                    if qty > 0:
                        orders.append({"side": "sell", "symbol": s, "qty": qty,
                                       "max_slippage_bps": PROBE_SLIPPAGE_BPS})
        return orders


_bot = Bot()
if __name__ == "__main__":
    makefun_bars.run(_bot.on_batch, on_hello=_bot.on_hello)
