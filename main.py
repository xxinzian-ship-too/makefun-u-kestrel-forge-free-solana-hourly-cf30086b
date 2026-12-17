"""Free Solana Hourly Bars Sprint II: bars-replay/v1 momentum bot. handwritten dec17

Hourly cross-sectional momentum behind a moving-average trend gate:
hold the top 4 risers, keep 2000 bps of equity in cash, stop out at
500 bps below cost, cap slippage at 120 bps. Deterministic and
standard library only; vendor/makefun_bars.py owns the hello / batch /
done wire protocol and the one-reply-per-batch rule.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

TOP_N = 4
RESERVE_BPS = 2000
STOP_BPS = 500
SLIPPAGE_BPS = 120
FAST = 6
SLOW = 18
MIN_BARS = 5

closes_by_symbol = {}


def ingest(batch):
    for bar in batch.get("bars", []):
        series = closes_by_symbol.setdefault(bar["symbol"], [])
        series.append(int(bar["c"]))
        if len(series) > 80:
            del series[:-80]


def score(symbol):
    series = closes_by_symbol.get(symbol, [])
    if len(series) < MIN_BARS:
        return None
    anchor = series[-1 - min(FAST, len(series) - 1)]
    if anchor <= 0:
        return None
    trend = series[-SLOW:]
    if series[-1] * len(trend) <= sum(trend):
        return None
    return series[-1] / anchor - 1.0


def on_batch(state, batch):
    ingest(batch)
    if state.warming_up:
        return []
    orders = []
    exited = set()

    for symbol in sorted(state.positions):
        pos = state.positions[symbol]
        if pos.cost > 0 and state.value(symbol, pos.qty) * 10000 < pos.cost * (10000 - STOP_BPS):
            orders.append({"side": "sell", "symbol": symbol, "qty": pos.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
            exited.add(symbol)

    ranked = []
    for symbol in sorted(state.symbols):
        value = score(symbol)
        if value is not None and value > 0 and state.close(symbol) is not None:
            ranked.append((-value, symbol))
    ranked.sort()
    targets = [symbol for _, symbol in ranked[:TOP_N]]
    keep = set(targets)

    for symbol in sorted(state.positions):
        if symbol not in keep and symbol not in exited:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": state.positions[symbol].qty,
                           "max_slippage_bps": SLIPPAGE_BPS})

    if targets:
        budget = state.equity * (10000 - RESERVE_BPS) // 10000 // len(targets)
        cash = state.cash
        cap = state.hello["caps"]["max_orders_per_bar"]
        for symbol in targets:
            if len(orders) >= cap or cash <= 0:
                break
            held_value = (state.value(symbol, state.positions[symbol].qty)
                          if symbol in state.positions else 0)
            amount = min(budget - held_value, cash, state.weight_room(symbol))
            if amount <= 0:
                continue
            impact = state.impact_bps(symbol, amount)
            if impact is not None and impact > SLIPPAGE_BPS:
                amount = amount * SLIPPAGE_BPS // max(impact, 1)
            if amount <= 0:
                continue
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            cash -= amount
    return orders[:state.hello["caps"]["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
