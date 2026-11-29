"""Turn prices + fundamentals into BUY / SELL / HOLD signals with reasons."""
from dataclasses import dataclass, field

from .indicators import macd, rsi, sma


@dataclass
class Signal:
    symbol: str
    action: str            # BUY / SELL / HOLD
    price: float
    score: int
    reasons: list = field(default_factory=list)


def analyse(symbol, history, quote, cfg) -> Signal:
    s = cfg["strategy"]
    close = history["close"]
    price = quote.get("price") or float(close.iloc[-1])
    score, reasons = 0, []

    # --- Trend: fast vs slow moving average
    f, sl = sma(close, s["sma_fast"]), sma(close, s["sma_slow"])
    if len(close) >= s["sma_slow"] + 1:
        if f.iloc[-1] > sl.iloc[-1]:
            score += 1; reasons.append(f"Uptrend: SMA{s['sma_fast']} above SMA{s['sma_slow']}")
            if f.iloc[-2] <= sl.iloc[-2]:
                score += 1; reasons.append("Fresh golden cross")
        else:
            score -= 1; reasons.append(f"Downtrend: SMA{s['sma_fast']} below SMA{s['sma_slow']}")
            if f.iloc[-2] >= sl.iloc[-2]:
                score -= 1; reasons.append("Fresh death cross")

    # --- Momentum: RSI
    r = rsi(close, s["rsi_period"]).iloc[-1]
    if r < s["rsi_oversold"]:
        score += 1; reasons.append(f"RSI {r:.0f} oversold")
    elif r > s["rsi_overbought"]:
        score -= 1; reasons.append(f"RSI {r:.0f} overbought")

    # --- MACD
    line, sig = macd(close)
    if line.iloc[-1] > sig.iloc[-1]:
        score += 1; reasons.append("MACD bullish")
    else:
        score -= 1; reasons.append("MACD bearish")

    # --- Fundamentals: valuation
    pe = quote.get("pe")
    if pe:
        if 0 < pe <= s["max_pe"]:
            score += 1; reasons.append(f"Cheap P/E {pe:.1f}")
        elif pe > s["max_pe"] * 1.5:
            score -= 1; reasons.append(f"Expensive P/E {pe:.1f}")

    action = "HOLD"
    if score >= s["min_score_buy"]:
        action = "BUY"
    elif score <= s["max_score_sell"]:
        action = "SELL"

    # --- Stop-loss / take-profit override for stocks you hold
    pos = (cfg.get("positions") or {}).get(symbol)
    if pos and pos.get("avg_cost"):
        chg = (price - pos["avg_cost"]) / pos["avg_cost"] * 100
        if chg <= -s["stop_loss_pct"]:
            action = "SELL"; reasons.insert(0, f"STOP-LOSS hit ({chg:.1f}% vs cost)")
        elif chg >= s["take_profit_pct"]:
            action = "SELL"; reasons.insert(0, f"TAKE-PROFIT hit (+{chg:.1f}% vs cost)")
        elif action == "BUY":
            reasons.append("(already held)")

    return Signal(symbol, action, price, score, reasons)


def check_alerts(symbol, price, cfg):
    a = (cfg.get("alerts") or {}).get(symbol) or {}
    out = []
    if "above" in a and price >= a["above"]:
        out.append(f"{symbol} at {price} is ABOVE your alert {a['above']}")
    if "below" in a and price <= a["below"]:
        out.append(f"{symbol} at {price} is BELOW your alert {a['below']}")
    return out
