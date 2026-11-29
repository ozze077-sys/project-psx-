"""Vectorised factors for every stock on every day.

Each factor is a DataFrame (dates x symbols) with values +1 (bullish), 0 (neutral), -1 (bearish).
The model's score for a stock on a day = sum(weight[f] * factor[f]).
Weights are learned from how well each factor predicted next-day returns (see learn.py).
"""
import numpy as np
import pandas as pd

from .indicators import rsi as _rsi

# Factors used by the original rules + new candidates the model can learn to use (or ignore).
FACTOR_INFO = {
    "trend":     "20-day average above (+1) / below (-1) the 50-day average",
    "cross":     "fresh golden cross (+1) / death cross (-1) today",
    "rsi":       "RSI below 30 oversold (+1) / above 70 overbought (-1)",
    "macd":      "MACD line above (+1) / below (-1) its signal line",
    "sector":    "stock's sector in top quarter (+1) / bottom quarter (-1) by 1-month return",
    "mom20":     "up more than 5% (+1) / down more than 5% (-1) over 20 days",
    "rev5":      "fell more than 5% in 5 days (+1, bounce) / rose more than 5% (-1)",
    "volsurge":  "volume over 2x normal on an up day (+1) / down day (-1)",
    "high52":    "within 3% of its 1-year high (+1) / within 3% of its 1-year low (-1)",
}
DEFAULT_WEIGHTS = {"trend": 1, "cross": 1, "rsi": 1, "macd": 1, "sector": 1,
                   "mom20": 0, "rev5": 0, "volsurge": 0, "high52": 0}


def panels(mkt: pd.DataFrame):
    """Wide close / high / low / volume panels and each symbol's sector."""
    mkt = mkt[~mkt["symbol"].str.contains("-")]  # drop futures contracts
    # No-trade rows: PSX lists them with open/high/low = 0 and yesterday's close repeated.
    mkt = mkt[(mkt["volume"] > 0) & (mkt["high"] > 0) & (mkt["open"] > 0)]
    p = {k: mkt.pivot_table(index="date", columns="symbol", values=k) for k in ("close", "high", "low", "open", "volume")}
    sector = mkt.groupby("symbol")["sector"].last()
    return p, sector


def clean_returns(close: pd.DataFrame, band=0.105):
    """Daily returns with impossible moves removed.

    PSX limits a stock to ~7.5-10% per day (or Re 1 for cheap stocks), so a bigger close-to-close
    jump means a corporate action (bonus, right, split) or bad data - those days are set to NaN.
    """
    ret = close.pct_change(fill_method=None)
    allowed = np.maximum(band, 1.05 / close.shift(1))  # Re 1 rule for low-priced stocks
    bad = ret.abs() > allowed
    return ret.mask(bad), bad


def compute(close, volume, sector_of, fast=20, slow=50, rsi_n=14):
    sma_f, sma_s = close.rolling(fast).mean(), close.rolling(slow).mean()
    diff = np.sign(sma_f - sma_s)
    f = {}
    f["trend"] = diff
    f["cross"] = ((diff > 0) & (diff.shift(1) <= 0)).astype(int) - ((diff < 0) & (diff.shift(1) >= 0)).astype(int)
    r = close.apply(lambda s: _rsi(s.dropna(), rsi_n)).reindex(close.index)
    f["rsi"] = (r < 30).astype(int) - (r > 70).astype(int)
    ema12, ema26 = close.ewm(span=12, adjust=False).mean(), close.ewm(span=26, adjust=False).mean()
    line = ema12 - ema26
    f["macd"] = np.sign(line - line.ewm(span=9, adjust=False).mean())

    r20 = close / close.shift(20) - 1
    f["mom20"] = (r20 > 0.05).astype(int) - (r20 < -0.05).astype(int)
    r5 = close / close.shift(5) - 1
    f["rev5"] = (r5 < -0.05).astype(int) - (r5 > 0.05).astype(int)
    up = close > close.shift(1)
    surge = volume > 2 * volume.rolling(20).mean().shift(1)
    f["volsurge"] = (surge & up).astype(int) - (surge & ~up & (close < close.shift(1))).astype(int)
    hi, lo = close.rolling(250, min_periods=120).max(), close.rolling(250, min_periods=120).min()
    f["high52"] = (close >= hi * 0.97).astype(int) - (close <= lo * 1.03).astype(int)

    # sector: median 21-day return of each sector, ranked per day
    r21 = close / close.shift(21) - 1
    sec = sector_of.reindex(close.columns)
    sec_med = r21.T.groupby(sec).median().T                     # dates x sectors
    counts = sec.value_counts()
    sec_med = sec_med.loc[:, [c for c in sec_med.columns if counts.get(c, 0) >= 3]]
    pct = sec_med.rank(axis=1, pct=True)
    top, bot = (pct > 0.75).astype(int), (pct <= 0.25).astype(int)
    sec_score = top - bot
    f["sector"] = pd.DataFrame({s: sec_score[sec[s]] if sec[s] in sec_score.columns else 0
                                for s in close.columns}, index=close.index)

    for k in f:
        f[k] = f[k].where(close.notna()).fillna(0)
    return f


def score(f, weights):
    total = None
    for k, w in weights.items():
        if k in f and w:
            total = f[k] * w if total is None else total + f[k] * w
    return total
