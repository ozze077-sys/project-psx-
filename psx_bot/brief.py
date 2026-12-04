"""Morning brief: one pre-market run that turns market, sector, economy and news into today's plan.

    python main.py brief        (scheduled for 08:45 Mon-Fri by: python main.py schedule)

Layers (each adds or removes points from the stock's technical score):
  1. Market regime   - breadth (% stocks above 50-day avg), advance/decline, 20-day trend, KSE-100
  2. Sector strength - 1M / 3M median returns of every PSX sector, ranked
  3. Announcements   - dividends, results, discoveries, director/insider dealings (PSX company page)
  4. Economy & news  - USD/PKR, headlines from Dawn / Tribune / Business Recorder, read by Gemini
  5. Final plan      - BUY / SELL / HOLD with limit price, quantity and stop-loss
"""
import datetime as dt
import json
import os
from pathlib import Path

import pandas as pd
import requests

from .data import get_indices, get_quote, get_usd_pkr, load_market, sector_names
from .news import headlines
from .strategy import analyse

REPORTS = Path("reports")
MACRO_LOG = Path(".cache") / "macro_log.csv"

POSITIVE = ["dividend", "bonus", "discovery", "profit", "acquisition", "expansion", "agreement", "order received"]
NEGATIVE = ["loss", "default", "suspen", "winding", "penalty", "fire", "closure", "shutdown", "delist", "litigation", "fraud"]
INSIDER = ["disclosure of interest", "director", "substantial shareholding", "buy-back", "buyback",
           "buy back", "shareholding", "transfer of shares", "sponsor"]
EVENT = ["board meeting", "financial results", "general meeting", "agm", "eogm"]


# ------------------------------------------------------------------ 1. market regime
def market_regime(mkt: pd.DataFrame, indices: dict) -> dict:
    wide = mkt.pivot_table(index="date", columns="symbol", values="close")
    vol = mkt.pivot_table(index="date", columns="symbol", values="volume")
    liquid = vol.tail(20).mean() > 100_000
    w = wide.loc[:, liquid[liquid].index]

    sma50 = w.rolling(50).mean()
    last, prev = w.iloc[-1], w.iloc[-2]
    above50 = float(((last > sma50.iloc[-1]).sum() / last.notna().sum()) * 100)
    adv, dec = int((last > prev).sum()), int((last < prev).sum())
    ret20 = float(((w.iloc[-1] / w.iloc[-21] - 1) * 100).median())

    pts, why = 0, []
    if above50 > 60: pts += 1; why.append(f"{above50:.0f}% of liquid stocks above 50-day average (strong breadth)")
    elif above50 < 40: pts -= 1; why.append(f"only {above50:.0f}% of liquid stocks above 50-day average (weak breadth)")
    else: why.append(f"{above50:.0f}% of liquid stocks above 50-day average")
    if ret20 > 2: pts += 1; why.append(f"typical stock up {ret20:.1f}% over 20 days")
    elif ret20 < -2: pts -= 1; why.append(f"typical stock down {ret20:.1f}% over 20 days")
    ratio = adv / max(dec, 1)
    if ratio > 1.5: pts += 1; why.append(f"last session {adv} up vs {dec} down")
    elif ratio < 0.67: pts -= 1; why.append(f"last session {adv} up vs {dec} down")
    k = indices.get("KSE100", {})
    if k:
        why.append(f"KSE-100 {k['current']:,.0f} ({k['change_pct']:+.2f}%)")

    regime = "RISK-ON" if pts >= 2 else "RISK-OFF" if pts <= -2 else "NEUTRAL"
    return {"regime": regime, "points": pts, "pct_above_sma50": round(above50, 1), "advancers": adv,
            "decliners": dec, "median_ret_20d": round(ret20, 2), "kse100": k, "reasons": why,
            "last_session": str(w.index[-1].date())}


# ------------------------------------------------------------------ 2. sector strength
def sector_strength(mkt: pd.DataFrame, names: dict) -> pd.DataFrame:
    wide = mkt.pivot_table(index="date", columns="symbol", values="close")
    vol = mkt.pivot_table(index="date", columns="symbol", values="volume").tail(20).mean()
    sector_of = mkt.groupby("symbol")["sector"].last()
    n = len(wide)
    r1 = (wide.iloc[-1] / wide.iloc[-min(21, n)] - 1) * 100
    r3 = (wide.iloc[-1] / wide.iloc[-min(63, n)] - 1) * 100
    above = wide.iloc[-1] > wide.rolling(50).mean().iloc[-1]
    df = pd.DataFrame({"sector": sector_of, "r1m": r1, "r3m": r3, "above": above, "vol": vol}).dropna()
    df = df[df["vol"] > 20_000]
    g = df.groupby("sector").agg(stocks=("r1m", "size"), ret_1m=("r1m", "median"),
                                 ret_3m=("r3m", "median"), pct_above_50=("above", "mean"))
    g = g[g["stocks"] >= 3]
    g["pct_above_50"] *= 100
    g["strength"] = g["ret_1m"] * 0.5 + g["ret_3m"] * 0.25 + (g["pct_above_50"] - 50) * 0.05
    g = g.sort_values("strength", ascending=False)
    g["rank"] = range(1, len(g) + 1)
    g["name"] = [names.get(c, c) for c in g.index]
    return g.round(2)


# ------------------------------------------------------------------ 3. announcements
def announcement_flags(anns, days=14):
    cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    recent = [a for a in anns if a["date"] >= cutoff]
    flags, adj = [], 0
    for a in recent:
        t = a["title"].lower()
        if any(k in t for k in INSIDER):
            flags.append(("INSIDER", a))
        elif any(k in t for k in NEGATIVE):
            flags.append(("NEGATIVE", a)); adj -= 1
        elif any(k in t for k in POSITIVE):
            flags.append(("POSITIVE", a)); adj += 1
        elif any(k in t for k in EVENT):
            flags.append(("EVENT", a))
    return max(-1, min(1, adj)), flags


# ------------------------------------------------------------------ 4. economy + news via Gemini
def macro_snapshot(indices):
    usd = get_usd_pkr()
    prev = None
    if MACRO_LOG.exists():
        hist = pd.read_csv(MACRO_LOG)
        older = hist[hist["date"] < dt.date.today().isoformat()]
        if len(older):
            prev = older.iloc[-1]
    MACRO_LOG.parent.mkdir(exist_ok=True)
    k = indices.get("KSE100", {}).get("current")
    new = not MACRO_LOG.exists()
    with MACRO_LOG.open("a") as f:
        if new:
            f.write("date,usd_pkr,kse100\n")
        f.write(f"{dt.date.today()},{usd or ''},{k or ''}\n")
    snap = {"usd_pkr": round(usd, 2) if usd else None}
    if prev is not None and usd and pd.notna(prev["usd_pkr"]):
        snap["usd_pkr_change_since"] = {"date": prev["date"], "change": round(usd - prev["usd_pkr"], 2)}
    return snap


def gemini_market_view(macro, regime, sectors, news, candidates, cfg):
    key = os.getenv("GEMINI_API_KEY")
    ai = cfg.get("ai") or {}
    if not ai.get("enabled", True) or not (key or os.getenv("GROQ_API_KEY")):
        return None
    payload = {
        "date": str(dt.date.today()),
        "macro": macro,
        "market_regime": {k: regime[k] for k in ("regime", "pct_above_sma50", "advancers", "decliners", "median_ret_20d", "kse100")},
        "sectors_strongest": sectors.head(6)[["name", "ret_1m", "ret_3m"]].to_dict("records"),
        "sectors_weakest": sectors.tail(6)[["name", "ret_1m", "ret_3m"]].to_dict("records"),
        "all_sector_names": list(sectors["name"]),
        "headlines": [f"[{h['source']}] {h['title']} - {h['summary'][:160]}" for h in news],
        "stocks": [{"symbol": c["symbol"], "sector": c["sector_name"],
                    "announcements": [a["title"] for a in c["announcements"][:4]]} for c in candidates],
    }
    prompt = (
        "You are a cautious Pakistan Stock Exchange (PSX) strategist writing a pre-market brief. "
        "Use ONLY the data and headlines given; do not invent figures. If a fact (e.g. SBP policy rate, "
        "inflation, IMF, oil, politics) is not in the headlines, say it is not mentioned.\n"
        "Judge: overall economy, today's market outlook, which PSX sectors the news helps or hurts "
        "(use names from all_sector_names), and any stock-specific news.\n"
        "Reply as JSON exactly:\n"
        '{"macro_summary": "3-4 sentences", "market_outlook": "BULLISH|NEUTRAL|BEARISH", '
        '"outlook_reason": "1-2 sentences", '
        '"sector_views": [{"sector": "<name>", "view": "POSITIVE|NEGATIVE", "reason": "..."}], '
        '"stock_views": [{"symbol": "<symbol>", "view": "POSITIVE|NEGATIVE", "reason": "..."}], '
        '"key_risks": ["..."], "watch_today": ["events / data to watch today"]}\n\n'
        + json.dumps(payload, default=str)
    )
    # Groq first (answers in seconds), Gemini as fallback
    from .ai_advisor import _groq
    g = _groq(prompt)
    if g and g.get("market_outlook"):
        g["source"] = g.get("model", "Groq")
        return g
    if not key:
        return None
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}}
    for model in (ai.get("model", "gemini-flash-lite-latest"), ai.get("fallback_model", "gemini-flash-latest")):
        for _ in range(2):
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  headers={"x-goog-api-key": key}, json=body, timeout=180)
                if r.status_code in (429, 500, 503):
                    continue
                r.raise_for_status()
                return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
            except Exception as e:
                err = e
    print("  Gemini market view unavailable")
    return None


# ------------------------------------------------------------------ 5. final plan
def run_brief(cfg, screen_top=8):
    print("Morning brief: loading market data...")
    mkt = load_market()
    names = sector_names()
    indices = get_indices()
    regime = market_regime(mkt, indices)
    sectors = sector_strength(mkt, names)
    print(f"  Market regime: {regime['regime']}")

    # --- technical screen of the whole liquid market (no network needed)
    s = cfg["strategy"]
    vol20 = mkt.groupby("symbol")["volume"].apply(lambda v: v.tail(20).mean())
    liquid = vol20[vol20 > cfg.get("brief", {}).get("min_avg_volume", 200_000)].index
    liquid = [x for x in liquid if "-" not in x]  # drop futures contracts like SSGC-NOV
    scores = []
    for sym, g in mkt[mkt["symbol"].isin(liquid)].groupby("symbol"):
        h = g.set_index("date")[["close", "volume"]].sort_index()
        if len(h) >= s["sma_slow"] + 2:
            sig = analyse(sym, h, {"price": h["close"].iloc[-1], "pe": None}, cfg)
            scores.append((sig.score, sym))
    scores.sort(reverse=True)
    screened = [sym for sc, sym in scores[:screen_top] if sc > 0]

    held = list((cfg.get("positions") or {}).keys())
    universe = list(dict.fromkeys(held + cfg["watchlist"] + screened))
    sector_of = mkt.groupby("symbol")["sector"].last()
    sec_rank = sectors["rank"].to_dict()
    n_sec = len(sectors)

    print(f"  Checking {len(universe)} stocks (watchlist + holdings + {len(screened)} from market scan)...")
    candidates = []
    for sym in universe:
        g = mkt[mkt["symbol"] == sym]
        if g.empty:
            print(f"  {sym}: no recent trading data, skipped")
            continue
        try:
            q = get_quote(sym)
        except Exception as e:
            q = {"price": None, "pe": None, "announcements": []}
            print(f"  {sym}: company page failed ({e})")
        code = sector_of.get(sym)
        candidates.append({"symbol": sym, "sector": code, "sector_name": names.get(code, code),
                           "history": g.set_index("date")[["close", "volume"]].sort_index(),
                           "quote": q, "announcements": q.get("announcements", []),
                           "source": "holding" if sym in held else "watchlist" if sym in cfg["watchlist"] else "scan"})

    news = headlines()
    macro = macro_snapshot(indices)
    print(f"  {len(news)} headlines; asking Gemini for the economy / sector / news view...")
    view = gemini_market_view(macro, regime, sectors, news, candidates, cfg) or {}
    sec_view = {v["sector"].lower(): v for v in view.get("sector_views", []) if v.get("sector")}
    stk_view = {v["symbol"].upper(): v for v in view.get("stock_views", []) if v.get("symbol")}

    cautious = regime["regime"] == "RISK-OFF" or view.get("market_outlook") == "BEARISH"
    buy_bar = s["min_score_buy"] + (2 if cautious else 0)
    size_factor = 0.5 if cautious else 1.0

    plan = []
    for c in candidates:
        sym, q = c["symbol"], c["quote"]
        if not q.get("price"):
            q["price"] = float(c["history"]["close"].iloc[-1])
        sig = analyse(sym, c["history"], q, cfg)
        score, reasons = sig.score, list(sig.reasons)

        rank = sec_rank.get(c["sector"])
        if rank:
            if rank <= max(1, n_sec // 4):
                score += 1; reasons.append(f"Strong sector: {c['sector_name']} #{rank}/{n_sec}")
            elif rank > n_sec - n_sec // 4:
                score -= 1; reasons.append(f"Weak sector: {c['sector_name']} #{rank}/{n_sec}")
        sv = sec_view.get((c["sector_name"] or "").lower())
        if sv:
            d = 1 if sv["view"] == "POSITIVE" else -1
            score += d; reasons.append(f"News {'helps' if d > 0 else 'hurts'} sector: {sv['reason']}")

        adj, flags = announcement_flags(c["announcements"])
        score += adj
        for kind, a in flags[:3]:
            reasons.append(f"{kind} announcement {a['date']}: {a['title'][:90]}")
        kv = stk_view.get(sym)
        if kv:
            d = 1 if kv["view"] == "POSITIVE" else -1
            score += d; reasons.append(f"News on stock: {kv['reason']}")

        action = "HOLD"
        stop_hit = any(r.startswith(("STOP-LOSS", "TAKE-PROFIT")) for r in sig.reasons)
        if stop_hit or score <= s["max_score_sell"]:
            action = "SELL" if sym in held else "AVOID"
        elif score >= buy_bar:
            action = "BUY"
        elif cautious and score >= s["min_score_buy"]:
            reasons.append("Would be BUY, but market is risky today - waiting")

        price = round(q["price"], 2)
        entry = {"symbol": sym, "sector": c["sector_name"], "source": c["source"], "action": action,
                 "score": score, "price": price, "pe": q.get("pe"), "reasons": reasons,
                 "insider_flags": [a for k, a in flags if k == "INSIDER"]}
        if action == "BUY":
            limit = round(price * 0.995, 2)  # bid slightly under last close
            entry.update(limit_price=limit,
                         qty=int(cfg["risk"]["max_order_value_pkr"] * size_factor // limit),
                         stop_loss=round(limit * (1 - s["stop_loss_pct"] / 100), 2),
                         take_profit=round(limit * (1 + s["take_profit_pct"] / 100), 2))
        elif action == "SELL":
            entry.update(limit_price=price, qty=cfg["positions"][sym]["qty"])
        plan.append(entry)

    order = {"SELL": 0, "BUY": 1, "HOLD": 2, "AVOID": 3}
    plan.sort(key=lambda e: (order[e["action"]], -e["score"]))

    # Only the strongest few BUYs become today's orders; the rest are kept on watch.
    max_buys = (cfg.get("brief") or {}).get("max_new_buys", 3)
    buys = [e for e in plan if e["action"] == "BUY"]
    for e in buys[max_buys:]:
        e["action"] = "HOLD"
        e["reasons"].append(f"BUY-quality, but only the top {max_buys} buys are taken per day - on watch")
        for k in ("limit_price", "qty", "stop_loss", "take_profit"):
            e.pop(k, None)
    plan.sort(key=lambda e: (order[e["action"]], -e["score"]))
    from .plain import explain
    for e in plan:
        explain(e)

    brief = {
        "date": str(dt.date.today()),
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "regime": regime,
        "cautious_mode": cautious,
        "macro": macro,
        "indices": indices,
        "ai_view": view,
        "sectors": sectors.reset_index().rename(columns={"index": "code"}).to_dict("records"),
        "headlines": news[:25],
        "plan": plan,
    }
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"brief_{dt.date.today()}.json"
    out.write_text(json.dumps(brief, indent=1, default=str), encoding="utf-8")
    _print(brief)
    print(f"\nSaved {out}")
    return brief


def latest_brief():
    files = sorted(REPORTS.glob("brief_*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def _print(b):
    r, v = b["regime"], b["ai_view"]
    print(f"\n===== PSX MORNING BRIEF {b['date']} =====")
    print(f"Market: {r['regime']}  |  " + "; ".join(r["reasons"]))
    if v:
        print(f"Outlook (Gemini): {v.get('market_outlook')} - {v.get('outlook_reason')}")
        print(f"Economy: {v.get('macro_summary')}")
    print("Top sectors: " + ", ".join(f"{s['name']} ({s['ret_1m']:+.1f}%)" for s in b["sectors"][:5]))
    print("Weak sectors: " + ", ".join(f"{s['name']} ({s['ret_1m']:+.1f}%)" for s in b["sectors"][-5:]))
    print("\nTODAY'S PLAN")
    for e in b["plan"]:
        extra = ""
        if e["action"] == "BUY":
            extra = f" -> limit {e['limit_price']} x {e['qty']}, stop {e['stop_loss']}, target {e['take_profit']}"
        elif e["action"] == "SELL":
            extra = f" -> sell {e['qty']} @ {e['limit_price']}"
        print(f"  {e['action']:<5} {e['symbol']:<7} score {e['score']:+d}  PKR {e['price']}{extra}")
