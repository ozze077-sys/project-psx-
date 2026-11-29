"""Daily learning loop: check data -> grade yesterday's picks -> learn factor weights -> pick for tomorrow.

    python main.py backtest   one-time: data accuracy check + 2-year test + starting weights
    python main.py evening    every trading day after close (scheduled): grade, learn, predict

Everything is measured as EXCESS return = stock's return minus the median stock's return that day,
so a pick only counts as good if it beat the market, not just because the whole market went up.
"""
import datetime as dt
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .data import load_market, sector_names
from .factors import DEFAULT_WEIGHTS, FACTOR_INFO, clean_returns, compute, panels, score

STATE = Path("model") / "model_state.json"
IC_LOG = Path("model") / "factor_ic.csv"
PRED_DIR = Path("model") / "predictions"
REPORTS = Path("reports")
MIN_VOL = 100_000      # liquid = 20-day average volume above this
TOP_N = 3              # buys per day
LOOKBACK_LEARN = 120   # trading days used to learn weights
SHRINK = 0.3           # how fast weights move each day (0 = never, 1 = jump to new estimate)
HORIZON = 5            # trading days a pick is held: buy next open, sell close HORIZON days later


# ------------------------------------------------------------------ data
def load_all():
    mkt = load_market()
    p, sector = panels(mkt)
    ret, bad = clean_returns(p["close"])
    liquid = (p["volume"].rolling(20, min_periods=10).mean() > MIN_VOL) & (p["close"] >= 1)
    # Realistic trade: signal at today's close -> buy at NEXT day's open -> sell at the close
    # HORIZON trading days later. (Buying at today's close is not realistic: stocks locked at the
    # upper cap have no sellers; 1-day moves were mostly noise in testing.)
    c = p["close"].mask((p["close"] > p["high"] * 1.001) | (p["close"] < p["low"] * 0.999))
    fwd = c.shift(-HORIZON) / p["open"].shift(-1) - 1
    jumps = bad.rolling(HORIZON + 1).max().shift(-HORIZON).fillna(0).astype(bool)
    fwd = fwd.mask(jumps | (fwd.abs() > 0.6))              # corporate action inside the window = unusable
    mkt_med = fwd.where(liquid).median(axis=1)
    excess = fwd.sub(mkt_med, axis=0)
    f = compute(p["close"], p["volume"], sector)
    return {"p": p, "sector": sector, "ret": ret, "bad": bad, "liquid": liquid,
            "fwd": fwd, "excess": excess, "mkt_med": mkt_med, "f": f}


def data_check(d) -> dict:
    """Data accuracy report."""
    p, bad, liquid = d["p"], d["bad"], d["liquid"]
    close = p["close"]
    dates = close.index
    gaps = [(a.date(), b.date()) for a, b in zip(dates[:-1], dates[1:]) if (b - a).days > 4]
    recent_bad = bad.iloc[-30:]
    jumps = [(str(dd.date()), s, round(float(d["p"]["close"].loc[dd, s] / d["p"]["close"].shift(1).loc[dd, s] - 1) * 100, 1))
             for dd, row in recent_bad.iterrows() for s in row.index[row.values]][:15]
    zero_vol = int(((p["volume"] == 0) & close.notna()).sum().sum())
    hl_bad = int(((p["high"] < p["low"]) | (p["close"] > p["high"] * 1.001) | (p["close"] < p["low"] * 0.999)).sum().sum())
    # (no-trade rows are already removed in panels(); anything left here is a real data error)
    rep = {
        "first_day": str(dates[0].date()), "last_day": str(dates[-1].date()), "trading_days": len(dates),
        "symbols": int(close.shape[1]), "avg_liquid_stocks": int(liquid.sum(axis=1).mean()),
        "gaps_over_4_days": [f"{a} -> {b}" for a, b in gaps],
        "impossible_moves_removed": int(bad.sum().sum()),
        "recent_impossible_moves": jumps,
        "zero_volume_rows": zero_vol, "close_outside_high_low": hl_bad,
    }
    rep["kaggle_check"] = _kaggle_check(close)
    return rep


def _kaggle_check(close):
    """Compare our PSX prices with the Kaggle dataset where dates overlap."""
    f = Path("data/kaggle/psx_stock_prices_daily.csv")
    if not f.exists():
        return "Kaggle data not present"
    k = pd.read_csv(f, usecols=["date", "symbol", "close"], parse_dates=["date"])
    kw = k.pivot_table(index="date", columns="symbol", values="close")
    common_d = close.index.intersection(kw.index)
    common_s = close.columns.intersection(kw.columns)
    if len(common_d) < 20:
        return f"only {len(common_d)} overlapping days"
    a = close.loc[common_d, common_s].pct_change(fill_method=None)
    b = kw.loc[common_d, common_s].pct_change(fill_method=None)
    corr = a.corrwith(b).dropna()
    ratio = (kw.loc[common_d, common_s] / close.loc[common_d, common_s]).median()
    return {"overlap_days": len(common_d), "overlap_stocks": len(common_s),
            "daily_return_correlation_median": round(float(corr.median()), 3),
            "stocks_with_corr_below_0.9": sorted(corr[corr < 0.9].index.tolist()),
            "kaggle_price_vs_psx_median_ratio": round(float(ratio.median()), 3),
            "note": "ratio < 1 means Kaggle prices are dividend/bonus-adjusted; returns are what matter"}


# ------------------------------------------------------------------ factor quality
def daily_ic(d, start=None):
    """Per day, per factor: correlation between factor value and next-day excess return."""
    rows = []
    ex, liq, f = d["excess"], d["liquid"], d["f"]
    for day in ex.index[:-HORIZON]:
        if start is not None and day < start:
            continue
        m = liq.loc[day] & ex.loc[day].notna()
        if m.sum() < 30:
            continue
        y = ex.loc[day][m]
        row = {"date": str(day.date())}
        for k in f:
            x = f[k].loc[day][m]
            row[k] = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 else np.nan
        rows.append(row)
    return pd.DataFrame(rows)


def factor_table(d):
    """For each factor: average next-day excess return when +1 vs -1, and hit rate."""
    ex, liq = d["excess"], d["liquid"]
    out = []
    for k, fac in d["f"].items():
        for v in (1, -1):
            m = liq & (fac == v) & ex.notna()
            vals = ex.where(m).stack().dropna()
            if len(vals):
                out.append({"factor": k, "signal": "+1" if v > 0 else "-1", "cases": int(len(vals)),
                            "avg_excess_%": round(float(vals.mean()) * 100, 3),
                            "beat_market_%": round(float((vals > 0).mean()) * 100, 1)})
    return pd.DataFrame(out)


def learn_weights(ic: pd.DataFrame, old=None):
    """Turn recent factor ICs into weights. Unreliable factors (|t| < 1) shrink to 0."""
    recent = ic.tail(LOOKBACK_LEARN)
    est = {}
    stats = {}
    for k in FACTOR_INFO:
        s = recent[k].dropna()
        if len(s) < 20:
            est[k] = 0.0
            continue
        # daily windows overlap by HORIZON days, so the effective sample is ~len/HORIZON
        mean, t = s.mean(), s.mean() / (s.std() / np.sqrt(len(s) / HORIZON) + 1e-12)
        stats[k] = {"mean_ic": round(float(mean), 4), "t": round(float(t), 2), "days": int(len(s))}
        est[k] = float(mean) if abs(t) >= 1.0 else 0.0
    scale = np.mean([abs(v) for v in est.values() if v]) or 1.0
    est = {k: float(np.clip(v / scale, -1, 2)) for k, v in est.items()}
    if old:
        est = {k: round((1 - SHRINK) * old.get(k, 0) + SHRINK * est[k], 3) for k in est}
    else:
        est = {k: round(v, 3) for k, v in est.items()}
    return est, stats


def simulate(d, weights, top_n=TOP_N, start=None):
    """Each day buy the top-N scored liquid stocks at the close, sell next close."""
    s = score(d["f"], weights).where(d["liquid"])
    res = []
    for day in s.index[:-HORIZON]:
        if start is not None and day < start:
            continue
        row = s.loc[day].dropna()
        row = row[row > 0]
        if row.empty:
            continue
        picks = row.nlargest(top_n).index
        r = d["fwd"].loc[day, picks].dropna()
        if len(r):
            res.append({"date": day, "ret": r.mean(), "mkt": d["mkt_med"].loc[day], "n": len(r)})
    return pd.DataFrame(res)


def _sim_summary(sim):
    if sim.empty:
        return {}
    ex = sim["ret"] - sim["mkt"]
    return {"picks_days": len(sim), "avg_return_%": round(sim["ret"].mean() * 100, 2),
            "avg_market_%": round(sim["mkt"].mean() * 100, 2),
            "avg_excess_%": round(ex.mean() * 100, 2),
            "beat_market_%": round((ex > 0).mean() * 100, 1),
            "win_rate_%": round((sim["ret"] > 0).mean() * 100, 1)}


# ------------------------------------------------------------------ state
def load_state():
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"weights": dict(DEFAULT_WEIGHTS), "history": []}


def save_state(st):
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, default=str))


# ------------------------------------------------------------------ one-time backtest
def backtest(cfg):
    print("Loading PSX history...")
    d = load_all()
    rep = {"data_check": data_check(d)}
    print(json.dumps(rep["data_check"], indent=1, default=str))

    print("\nScoring each factor on every day...")
    ic = daily_ic(d)
    IC_LOG.parent.mkdir(exist_ok=True)
    ic.to_csv(IC_LOG, index=False)
    rep["factor_table"] = factor_table(d).to_dict("records")

    # Honest test: learn weights on the first part, test on the last 120 days it never saw.
    split = d["excess"].index[-LOOKBACK_LEARN - HORIZON - 1]
    train_ic = ic[pd.to_datetime(ic["date"]) < split]
    w_learned, stats_train = learn_weights(train_ic)
    rep["test_period_start"] = str(split.date())
    rep["old_rules_on_test"] = _sim_summary(simulate(d, DEFAULT_WEIGHTS, start=split))
    rep["learned_on_test"] = _sim_summary(simulate(d, w_learned, start=split))
    rep["learned_weights_from_train"] = w_learned

    # Starting weights for live use: learned on all data
    w_all, stats_all = learn_weights(ic)
    rep["factor_stats"] = stats_all
    rep["weights_now"] = w_all
    st = load_state()
    st["weights"] = w_all
    st["history"].append({"date": str(dt.date.today()), "event": "backtest", "weights": w_all})
    save_state(st)

    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"backtest_{dt.date.today()}.json"
    out.write_text(json.dumps(rep, indent=1, default=str))
    _print_backtest(rep)
    print(f"\nSaved {out}")
    return rep


def _print_backtest(rep):
    print("\n=== FACTOR TABLE (next-day excess return vs market) ===")
    ft = pd.DataFrame(rep["factor_table"])
    print(ft.to_string(index=False))
    print("\n=== FACTOR RELIABILITY (mean IC, t-stat) ===")
    for k, v in rep["factor_stats"].items():
        print(f"  {k:9} IC {v['mean_ic']:+.4f}  t {v['t']:+.2f}  -> weight {rep['weights_now'][k]:+.2f}   ({FACTOR_INFO[k]})")
    print(f"\n=== TEST on unseen days from {rep['test_period_start']} (top {TOP_N} picks, buy next open, hold {HORIZON} days) ===")
    print("  Old rules:      ", rep["old_rules_on_test"])
    print("  Learned weights:", rep["learned_on_test"])


# ------------------------------------------------------------------ daily loop
def _next_after(index, day):
    later = index[index > day]
    return later[0] if len(later) else None


# Plain-language meaning of each factor side: (when +1, when -1)
PLAIN = {
    "trend":    ("has been rising steadily for the last few weeks", "has been falling for the last few weeks"),
    "cross":    ("has just turned from falling to rising", "has just turned from rising to falling"),
    "rsi":      ("has dropped a lot recently and looks cheap", "has been bought heavily in recent days"),
    "macd":     ("is picking up speed upwards", "is losing speed"),
    "sector":   ("belongs to one of the strongest sectors this month", "belongs to one of the weakest sectors this month"),
    "mom20":    ("is up more than 5% this month", "is down more than 5% this month"),
    "rev5":     ("fell more than 5% this week", "jumped more than 5% this week"),
    "volsurge": ("traded more than twice its normal volume on an up day", "traded more than twice its normal volume on a down day"),
    "high52":   ("is trading close to its highest price of the year", "is trading close to its lowest price of the year"),
}


def plain_explain(e, weights):
    """Simple, non-technical explanation of a pick."""
    good = [PLAIN[k][0 if v > 0 else 1] for k, v in e["factors"].items() if v and weights.get(k) and v * weights[k] > 0]
    bad = [PLAIN[k][0 if v > 0 else 1] for k, v in e["factors"].items() if v and weights.get(k) and v * weights[k] < 0]
    join = lambda xs: xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    sym = e["symbol"]
    if e["action"] == "BUY":
        t = f"{sym} {join(good)}." if good else f"{sym} scored well overall."
        t += (" In our 2-year test, shares showing these signs usually did better than the average share"
              " over the next week.")
        if bad:
            t += f" One warning sign: it {join(bad)}."
        t += (f" Plan: buy tomorrow at Rs {e['limit']} or lower (only if the price comes down to it). "
              f"If it falls to Rs {e['stop']}, sell to stop the loss. Aim to sell at Rs {e['target']}. "
              f"We check it every evening and give the final result after {HORIZON} trading days.")
    elif e["action"] == "SELL":
        t = f"{sym} {join(bad)}." if bad else f"{sym} scored poorly overall."
        t += " Shares like this have usually done worse than the average share over the next week, so consider selling."
    else:
        t = f"{sym} " + (join(good) if good else "is close to a buy signal") + ". Not bought yet - on watch."
    return t


def _side(k, v):
    """Plain description of the side of a factor that is active, e.g. 'RSI above 70 overbought'."""
    plus, minus = FACTOR_INFO[k].split(" / ")
    text = plus if v > 0 else minus
    return f"{k}: " + text.replace("(+1)", "").replace("(-1)", "").replace("(+1, bounce)", "").strip()


def _is_share(sym):
    """Exclude government bonds / sukuk / T-bills (e.g. P01GIS210127) - shares only."""
    import re
    return not (re.search(r"\d", sym) and len(sym) > 5) and "GIS" not in sym and "SUK" not in sym


def predict(d, weights, cfg, made_on):
    s = score(d["f"], weights)
    day = made_on
    sc = s.loc[day].where(d["liquid"].loc[day]).dropna()
    sc = sc[[_is_share(x) for x in sc.index]]
    close = d["p"]["close"].loc[day]
    names = sector_names()
    sl, tp = cfg["strategy"]["stop_loss_pct"] / 100, cfg["strategy"]["take_profit_pct"] / 100
    budget = cfg["risk"]["max_order_value_pkr"]

    def entry(sym, action):
        c = float(close[sym])
        e = {"symbol": sym, "action": action, "score": round(float(s.loc[day, sym]), 2), "close": c,
             "sector": names.get(str(d["sector"].get(sym)), d["sector"].get(sym)),
             "factors": {k: int(d["f"][k].loc[day, sym]) for k in d["f"]}}
        if action == "BUY":
            lim = round(c * 0.995, 2)
            e.update(limit=lim, qty=max(1, int(budget // lim)), stop=round(lim * (1 - sl), 2), target=round(lim * (1 + tp), 2))
        e["why_detail"] = [f"{_side(k, v)} -> {'helps' if v * weights[k] > 0 else 'hurts'} ({v * weights[k]:+.2f})"
                    for k, v in e["factors"].items() if v and weights.get(k)]
        e["why"] = e["why_detail"]
        e["plain"] = plain_explain(e, weights)
        return e

    # tie-break equal scores by liquidity (20-day average traded value): easier to buy/sell fairly
    tv = (d["p"]["close"] * d["p"]["volume"]).rolling(20).mean().loc[day].reindex(sc.index).fillna(0)
    rank = sc + 1e-3 * tv.rank(pct=True)
    buys = [entry(sym, "BUY") for sym in rank[sc > 0].nlargest(TOP_N).index]
    held = list((cfg.get("positions") or {}).keys())
    sells = [entry(sym, "SELL") for sym in held if sym in sc.index and sc[sym] <= -1.5]
    watch = [entry(sym, "WATCH") for sym in rank.nlargest(TOP_N + 7).index[TOP_N:]]
    pred = {"made_on": str(day.date()), "for": "next trading day", "weights": weights,
            "buys": buys, "sells": sells, "watch": watch}
    PRED_DIR.mkdir(parents=True, exist_ok=True)
    (PRED_DIR / f"pred_{day.date()}.json").write_text(json.dumps(pred, indent=1))
    return pred


def grade(d, entries, day, kind):
    """Grade picks against what actually happened on `day`."""
    p = d["p"]
    med = float(d["ret"].loc[day].where(d["liquid"].shift(1).loc[day]).median())
    out = []
    for e in entries:
        sym = e["symbol"]
        if sym not in p["close"].columns or pd.isna(p["close"].loc[day, sym]):
            out.append({**e, "result": "no trade data"})
            continue
        prev = float(e.get("close") or e.get("price"))
        o, h, l, c = (float(p[k].loc[day, sym]) for k in ("open", "high", "low", "close"))
        r = c / prev - 1
        g = {"symbol": sym, "action": e["action"], "prev_close": prev, "open": o, "high": h, "low": l, "close": c,
             "return_%": round(r * 100, 2), "market_%": round(med * 100, 2), "excess_%": round((r - med) * 100, 2)}
        if e["action"] == "BUY":
            lim = e.get("limit") or e.get("limit_price") or prev
            g["filled"] = bool(l <= lim)
            oc = (p["close"].loc[day] / p["open"].loc[day] - 1).where(d["liquid"].shift(1).loc[day])
            mkt_oc = float(oc.median())
            g["market_open_to_close_%"] = round(mkt_oc * 100, 2)
            if g["filled"]:
                fill = min(o, lim)                       # opens below limit -> filled at open
                g["fill_price"] = round(fill, 2)
                g["return_from_entry_%"] = round((c / fill - 1) * 100, 2)
                stop, tgt = e.get("stop") or e.get("stop_loss"), e.get("target") or e.get("take_profit")
                g["stop_hit"] = bool(stop and l <= stop)
                g["target_hit"] = bool(tgt and h >= tgt)
                g["correct"] = (c / fill - 1) > mkt_oc
            else:
                g["correct"] = None                      # order would not have filled - no trade
        else:  # SELL / AVOID: right if it did worse than the market
            g["correct"] = r < med
        out.append(g)
    return out


def grade_final(d, entries, made_day):
    """Final result of picks made on made_day: buy at day-1 open (or limit), sell at close on day HORIZON."""
    idx = d["p"]["close"].index
    later = idx[idx > made_day]
    if len(later) < HORIZON:
        return None
    win = later[:HORIZON]
    p, liq = d["p"], d["liquid"].loc[made_day]
    o1, cN = p["open"].loc[win[0]], p["close"].loc[win[-1]]
    mkt = float((cN / o1 - 1).where(liq).median())
    out = []
    for e in entries:
        sym = e["symbol"]
        if sym not in p["close"].columns or pd.isna(o1.get(sym)) or pd.isna(cN.get(sym)):
            out.append({"symbol": sym, "action": e["action"], "result": "no trade data"})
            continue
        lo, hi = float(p["low"].loc[win, sym].min()), float(p["high"].loc[win, sym].max())
        g = {"symbol": sym, "action": e["action"], "window": f"{win[0].date()} -> {win[-1].date()}",
             "market_%": round(mkt * 100, 2)}
        if e["action"] == "BUY":
            lim = e.get("limit") or e.get("limit_price") or e.get("close")
            day1_low = float(p["low"].loc[win[0], sym])
            g["filled"] = day1_low <= lim
            if not g["filled"]:
                g["correct"] = None
                out.append(g)
                continue
            fill = min(float(o1[sym]), lim)
            r = float(cN[sym]) / fill - 1
            g.update({"fill_price": round(fill, 2), "exit_close": float(cN[sym]),
                      "return_%": round(r * 100, 2), "excess_%": round((r - mkt) * 100, 2),
                      "stop_hit": bool(e.get("stop") and lo <= e["stop"]),
                      "target_hit": bool(e.get("target") and hi >= e["target"]),
                      "correct": r > mkt})
        else:
            r = float(cN[sym]) / float(e.get("close") or o1[sym]) - 1
            g.update({"return_%": round(r * 100, 2), "excess_%": round((r - mkt) * 100, 2), "correct": r < mkt})
        out.append(g)
    return out


def _llm_lessons(summary_text):
    """Short 'what did we learn' note from Groq (fallback: Gemini). Optional."""
    prompt = ("You are reviewing a PSX stock-picking model's daily results. Facts about the model: each factor is "
              "+1/0/-1; contribution = factor x weight; a NEGATIVE weight means the model learned the opposite of "
              "the textbook rule (e.g. rsi weight < 0 means overbought stocks tended to keep rising). 'IC' is the "
              "correlation between a factor and 5-day excess return over a window that just finished. Weights are "
              "updated automatically and slowly; do not invent changes that are not in the data. "
              "Based ONLY on the data below, "
              "write 4-6 short bullet points: what worked, what failed, likely reasons, and one concrete "
              "adjustment to consider. Be honest that one day is noisy.\n\n" + summary_text)
    key = os.getenv("GROQ_API_KEY")
    if key:
        try:
            r = requests.post("https://api.groq.com/openai/v1/chat/completions", timeout=90,
                              headers={"Authorization": f"Bearer {key}"},
                              json={"model": "openai/gpt-oss-120b", "temperature": 0.2,
                                    "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except Exception as e:
            print(f"  Groq unavailable ({e})")
    key = os.getenv("GEMINI_API_KEY")
    if key:
        try:
            r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent",
                              headers={"x-goog-api-key": key}, timeout=120,
                              json={"contents": [{"parts": [{"text": prompt}]}]})
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"  Gemini unavailable ({e})")
    return None


def evening(cfg, wait=False):
    import time
    for attempt in range(13 if wait else 1):
        d = load_all()
        last = d["p"]["close"].index[-1]
        if last.date() >= dt.date.today() or not wait:
            break
        print(f"Today's PSX closing file not published yet (latest {last.date()}); retrying in 15 min...")
        time.sleep(900)
    idx = d["p"]["close"].index
    print(f"Latest trading day in data: {last.date()}")

    # 1. Grade: yesterday's picks (day-1 update) and picks made HORIZON days ago (final result)
    graded, final = {}, {}
    for f in sorted(PRED_DIR.glob("pred_*.json")):
        pred = json.loads(f.read_text())
        made = pd.Timestamp(pred["made_on"])
        if _next_after(idx, made) == last:
            graded["model (day 1 of %d)" % HORIZON] = {"made_on": pred["made_on"],
                                                       "buys": grade(d, pred["buys"], last, "model"),
                                                       "sells": grade(d, pred["sells"], last, "model")}
        after = idx[idx > made]
        if len(after) >= HORIZON and after[HORIZON - 1] == last:
            final[pred["made_on"]] = grade_final(d, pred["buys"] + pred["sells"], made)
    brief = REPORTS / f"brief_{last.date()}.json"
    if brief.exists():
        b = json.loads(brief.read_text(encoding="utf-8"))
        picks = [e for e in b["plan"] if e["action"] in ("BUY", "SELL")]
        graded["morning_brief"] = {"made_on": b["date"], "picks": grade(d, picks, last, "brief")}

    # 2. Learn: the HORIZON-day window that started after prev_day has just completed
    prev_day = idx[idx < last][-HORIZON] if len(idx[idx < last]) >= HORIZON else idx[0]
    new_ic = daily_ic(d, start=prev_day)
    new_ic = new_ic[new_ic["date"] == str(prev_day.date())]
    ic = pd.read_csv(IC_LOG) if IC_LOG.exists() else pd.DataFrame()
    if not ic.empty:
        ic = ic[ic["date"] != str(prev_day.date())]
    ic = pd.concat([ic, new_ic], ignore_index=True)
    ic.to_csv(IC_LOG, index=False)
    st = load_state()
    old_w = dict(st["weights"])
    new_w, stats = learn_weights(ic, old=old_w)
    st["weights"] = new_w
    st["history"].append({"date": str(last.date()), "event": "evening", "weights": new_w,
                          "today_ic": {k: (None if pd.isna(v) else round(float(v), 4))
                                       for k, v in (new_ic.iloc[0].drop("date").items() if len(new_ic) else [])}})
    save_state(st)

    # 3. Predict next trading day
    pred = predict(d, new_w, cfg, last)

    # 4. Report
    rep = {"date": str(last.date()), "graded": graded, "final": final, "weights_before": old_w, "weights_after": new_w,
           "factor_stats": stats, "today_factor_ic": st["history"][-1]["today_ic"], "next_day_picks": pred}
    text = _report_text(rep)
    lessons = _llm_lessons(text)
    rep["lessons"] = lessons
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"evening_{last.date()}.json").write_text(json.dumps(rep, indent=1, default=str))
    md = text + ("\n\n## Lessons (AI review)\n" + lessons if lessons else "")
    (REPORTS / f"evening_{last.date()}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"\nSaved reports/evening_{last.date()}.md")
    return rep


def _report_text(rep):
    L = [f"# Evening report {rep['date']}", ""]
    for name, g in rep["graded"].items():
        L.append(f"## How did the {name.replace('_', ' ')} picks do? (made {g['made_on']})")
        rows = g.get("buys", []) + g.get("sells", []) + g.get("picks", [])
        if not rows:
            L.append("- no picks")
        for r in rows:
            if "return_%" not in r:
                L.append(f"- {r['symbol']}: {r.get('result')}")
                continue
            extra = ""
            if r["action"] == "BUY":
                extra = (f", limit {'filled' if r.get('filled') else 'NOT filled'}"
                         + (f", from entry {r['return_from_entry_%']:+.2f}%" if r.get("filled") else "")
                         + (", STOP hit" if r.get("stop_hit") else "") + (", TARGET hit" if r.get("target_hit") else ""))
            mark = "⏸️ no fill" if r.get("correct") is None else ("✅" if r["correct"] else "❌")
            L.append(f"- {mark} {r['action']} {r['symbol']}: {r['return_%']:+.2f}% "
                     f"(market {r['market_%']:+.2f}%, excess {r['excess_%']:+.2f}%){extra}")
        ok = [r["correct"] for r in rows if r.get("correct") is not None]
        if ok:
            L.append(f"- **Score: {sum(ok)}/{len(ok)} correct**")
        L.append("")
    for made, rows in rep.get("final", {}).items():
        L.append(f"## FINAL result of picks made {made} (held {HORIZON} days)")
        for r in rows or []:
            if r.get("correct") is None:
                L.append(f"- ⏸️ {r['action']} {r['symbol']}: " + (r.get("result") or "limit not filled - no trade"))
                continue
            L.append(f"- {'✅' if r['correct'] else '❌'} {r['action']} {r['symbol']}: {r['return_%']:+.2f}% "
                     f"(market {r['market_%']:+.2f}%, excess {r['excess_%']:+.2f}%)"
                     + (", STOP hit" if r.get("stop_hit") else "") + (", TARGET hit" if r.get("target_hit") else ""))
        L.append("")
    L.append("## What the model learned today")
    for k in rep["weights_after"]:
        a, b = rep["weights_before"].get(k, 0), rep["weights_after"][k]
        ic = (rep.get("today_factor_ic") or {}).get(k)
        L.append(f"- {k}: weight {a:+.2f} -> {b:+.2f}" + (f" (IC of the {HORIZON}-day window just finished: {ic:+.3f})" if ic is not None else ""))
    L.append("")
    L.append(f"## Picks for the next trading day (from {rep['next_day_picks']['made_on']} close)")
    for e in rep["next_day_picks"]["buys"]:
        L.append(f"- **BUY {e['symbol']}** ({e['sector']}, score {e['score']:+.2f}): {e.get('plain', '')}")
    for e in rep["next_day_picks"]["sells"]:
        L.append(f"- **SELL {e['symbol']}** (score {e['score']:+.2f}): {e.get('plain', '')}")
    L.append("- Watch: " + ", ".join(f"{e['symbol']} ({e['score']:+.1f})" for e in rep["next_day_picks"]["watch"]))
    return "\n".join(L)
