"""Deep analysis of one stock: ratios with plain interpretation, sector & peers, dividends, insiders,
interest-rate effect, fair-value estimates and expected return.

All numbers come from the PSX Data Portal (company page + screener) and the local price database.
Estimates are clearly labelled as rough guides, not promises.
"""
import datetime as dt
import json
import re
import statistics as stats

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup

from . import db
from .data import BASE, HEADERS, sector_names

# ------------------------------------------------------------------ PSX screener (P/E, dividend yield for all stocks)
SCREENER_COLS = ["symbol", "sector", "listed_in", "market_cap", "price", "change_pct", "change_1y_pct",
                 "pe", "div_yield", "free_float", "vol_30d"]


def _num(t):
    t = (t or "").replace(",", "").strip()
    m = re.match(r"^\(?(-?[\d.]+)\)?\s*([KMB]?)", t)
    if not m:
        return None
    v = float(m.group(1)) * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2)]
    return -v if t.startswith("(") else v


def screener(max_age_hours=12):
    """All listed stocks with sector, P/E and dividend yield (cached in SQLite, refreshed twice a day)."""
    con = db.connect()
    con.execute("CREATE TABLE IF NOT EXISTS screener (fetched_at TEXT, data TEXT)")
    r = con.execute("SELECT fetched_at, data FROM screener ORDER BY fetched_at DESC LIMIT 1").fetchone()
    if r and (dt.datetime.now() - dt.datetime.fromisoformat(r[0])).total_seconds() < max_age_hours * 3600:
        return pd.DataFrame(json.loads(r[1]))
    try:
        html = requests.get(f"{BASE}/screener", headers=HEADERS, timeout=90).text
        t = BeautifulSoup(html, "html.parser").find("table")
        rows = []
        for tr in t.select("tbody tr"):
            td = [x.get_text(" ", strip=True) for x in tr.select("td")]
            if len(td) >= 11:
                rows.append({"symbol": td[0], "sector": td[1], "listed_in": td[2], "market_cap": _num(td[3]),
                             "price": _num(td[4]), "change_pct": _num(td[5]), "change_1y_pct": _num(td[6]),
                             "pe": _num(td[7]), "div_yield": _num(td[8]), "free_float": _num(td[9]),
                             "vol_30d": _num(td[10])})
        with con:
            con.execute("DELETE FROM screener")
            con.execute("INSERT INTO screener VALUES (?,?)", (dt.datetime.now().isoformat(timespec="seconds"), json.dumps(rows)))
        return pd.DataFrame(rows)
    except Exception:
        return pd.DataFrame(json.loads(r[1])) if r else pd.DataFrame(columns=SCREENER_COLS)


# ------------------------------------------------------------------ company fundamentals (financials, ratios, equity)
def fundamentals(symbol, max_age_hours=12):
    """Annual + quarterly sales / profit / EPS, margin & growth ratios, market cap, shares, free float."""
    key = f"{symbol.upper()}#fund"
    cached = db.quote_get(key, max_age_hours * 60)
    if cached:
        return cached
    html = requests.get(f"{BASE}/company/{symbol}", headers=HEADERS, timeout=60).text
    s = BeautifulSoup(html, "html.parser")

    def table(t):
        heads = [th.get_text(" ", strip=True) for th in t.select("thead th")][1:]
        out = {}
        for tr in t.select("tbody tr"):
            td = [x.get_text(" ", strip=True) for x in tr.select("td")]
            if td:
                out[td[0]] = {h: _num(v) for h, v in zip(heads, td[1:])}
        return {"periods": heads, "rows": out}

    fin = s.select("#financialTab table")
    rat = s.select("#ratios table")
    eq = {}
    for it in s.select("#equity .stats_item"):
        lab, val = it.select_one(".stats_label"), it.select_one(".stats_value")
        if lab and val:
            k = lab.get_text(" ", strip=True)
            eq[k + (" %" if "%" in val.get_text() else "")] = _num(val.get_text())
    prof = s.select_one("#profile")
    desc = ""
    if prof:
        p = prof.select_one(".profile__item--decription p, .profile__item p")
        desc = p.get_text(" ", strip=True)[:600] if p else ""
    out = {"annual": table(fin[0]) if len(fin) > 0 else None,
           "quarterly": table(fin[1]) if len(fin) > 1 else None,
           "ratios": table(rat[0]) if rat else None,
           "equity": eq, "about": desc}
    db.quote_put(key, out)
    return out


# ------------------------------------------------------------------ helpers
def _first(d, name):
    """Latest value of a row (e.g. 'EPS') from an annual/quarterly table."""
    if not d or name not in d["rows"]:
        return None, None
    row = d["rows"][name]
    for p in d["periods"]:
        if row.get(p) is not None:
            return row[p], p
    return None, None


def _growth(d, name):
    if not d or name not in d["rows"] or len(d["periods"]) < 2:
        return None
    a, b = d["rows"][name].get(d["periods"][0]), d["rows"][name].get(d["periods"][1])
    if a is None or not b:
        return None
    return round((a / b - 1) * 100, 1) if b > 0 else None


RATE_EFFECT = [
    (("bank",), "positive_high",
     "Banks earn more when interest rates are HIGH (they charge more on loans). When the SBP cuts rates, bank profits usually shrink."),
    (("cement", "automobile", "steel", "engineering", "textile", "fertilizer", "power", "chemical", "paper", "glass", "sugar", "food", "pharma"),
     "negative_high",
     "Companies in this sector usually carry big loans. HIGH interest rates raise their interest bills and slow customer demand; rate CUTS usually help them."),
    (("oil & gas exploration", "exploration"), "neutral",
     "Exploration companies hold a lot of cash and little debt, so interest rates affect them less. Oil prices and gas circular debt matter more."),
    (("technology", "communication"), "negative",
     "Tech companies are valued on future growth. HIGH rates make future profits worth less today, so rate cuts usually lift tech shares."),
    (("insurance", "modaraba", "investment", "leasing"), "positive",
     "These companies invest premiums / funds in bonds and deposits, so HIGHER rates usually raise their investment income."),
    (("oil & gas marketing", "refinery"), "negative",
     "Fuel marketers and refineries borrow heavily to fund stock and receivables; HIGH rates increase their finance costs."),
]


def rate_effect(sector_name, policy_rate, div_yield):
    s = (sector_name or "").lower()
    kind, text = "neutral", "Interest rates have a moderate effect on this sector."
    for keys, k, t in RATE_EFFECT:
        if any(x in s for x in keys):
            kind, text = k, t
            break
    out = {"sector_sensitivity": kind, "explanation": text, "policy_rate": policy_rate}
    if policy_rate and div_yield:
        diff = div_yield - policy_rate
        out["yield_vs_rate"] = round(diff, 2)
        out["yield_comment"] = (
            f"Its dividend yield ({div_yield:.1f}%) is HIGHER than the SBP rate ({policy_rate:.1f}%), so it pays you more than a bank deposit just in dividends."
            if diff > 0 else
            f"Its dividend yield ({div_yield:.1f}%) is LOWER than the SBP rate ({policy_rate:.1f}%); a bank deposit / T-bill pays more, so you rely on the share price rising.")
    elif not policy_rate:
        out["yield_comment"] = "Set the current SBP policy rate in Settings to compare this stock's dividend with bank deposit rates."
    return out


# ------------------------------------------------------------------ main
def analyse_stock(symbol, quote, cfg, model_weights=None, brief=None):
    sym = symbol.upper()
    h = db.history(sym)
    h = h[h["close"] > 0]
    price = quote.get("price") or (float(h["close"].iloc[-1]) if len(h) else None)
    f = fundamentals(sym)
    sc = screener()
    me = sc[sc["symbol"] == sym].iloc[0].to_dict() if (len(sc) and (sc["symbol"] == sym).any()) else {}
    names = sector_names()
    sec_code = me.get("sector")
    sec_name = names.get(sec_code, sec_code)
    peers = sc[(sc["sector"] == sec_code)] if sec_code else sc.iloc[0:0]

    pe = quote.get("pe") or me.get("pe")
    eps_ttm = round(price / pe, 2) if pe and pe > 0 and price else None
    div_yield = me.get("div_yield") or None
    dps = round(price * div_yield / 100, 2) if div_yield and price else None
    payout = round(dps / eps_ttm * 100, 1) if dps and eps_ttm and eps_ttm > 0 else None
    eps_y, eps_period = _first(f["annual"], "EPS")
    gpm, _ = _first(f["ratios"], "Gross Profit Margin (%)")
    npm, _ = _first(f["ratios"], "Net Profit Margin (%)")
    eps_g, _ = _first(f["ratios"], "EPS Growth (%)")
    peg, _ = _first(f["ratios"], "PEG")
    sales_g = _growth(f["annual"], "Sales")
    profit_g = _growth(f["annual"], "Profit after Taxation")
    mcap = (f["equity"].get("Market Cap (000' s )") or 0) * 1000 or me.get("market_cap")
    shares = f["equity"].get("Shares")
    ff_pct = f["equity"].get("Free Float %") or None

    # peers
    valid_pe = peers[(peers["pe"] > 0) & (peers["pe"] < 200)]["pe"]
    sec_pe = round(float(valid_pe.median()), 2) if len(valid_pe) >= 3 else None
    valid_dy = peers[peers["div_yield"] > 0]["div_yield"]
    sec_dy = round(float(valid_dy.median()), 2) if len(valid_dy) >= 3 else None
    peer_rows = peers.sort_values("market_cap", ascending=False).head(8)
    peer_list = [{k: (None if (isinstance(v, float) and np.isnan(v)) else v) for k, v in r.items()}
                 for r in peer_rows[["symbol", "price", "pe", "div_yield", "change_1y_pct", "market_cap"]].to_dict("records")]

    # sector performance from the price database
    sector_perf = _sector_perf(sec_code)

    # price behaviour (risk / expected range)
    c = h["close"]
    r1 = c.pct_change().dropna().tail(250)
    vol_ann = round(float(r1.std() * np.sqrt(250) * 100), 1) if len(r1) > 30 else None
    r5 = (c.shift(-5) / c - 1).dropna().tail(250)
    hi52, lo52 = (float(c.tail(250).max()), float(c.tail(250).min())) if len(c) else (None, None)
    pos52 = round((price - lo52) / (hi52 - lo52) * 100) if hi52 and hi52 > lo52 else None
    week_sd = float(r5.std()) if len(r5) > 30 else None
    beta = _beta(sym, c)

    # fair value estimates
    rate = (cfg.get("macro") or {}).get("policy_rate")
    fair = []
    if eps_ttm and sec_pe:
        v = round(eps_ttm * sec_pe, 2)
        fair.append({"method": "Sector P/E", "value": v, "upside_pct": round((v / price - 1) * 100, 1),
                     "how": f"Profit per share Rs {eps_ttm} × the sector's typical P/E {sec_pe} = what the share would cost if it were valued like its peers."})
    if dps and rate:
        req = rate + 5.0
        v = round(dps / (req / 100), 2)
        fair.append({"method": "Dividend value", "value": v, "upside_pct": round((v / price - 1) * 100, 1),
                     "how": f"Yearly dividend Rs {dps} ÷ a required return of {req:.1f}% (SBP rate {rate}% + 5% for share risk)."})
    if hi52 and lo52:
        v = round((hi52 + lo52) / 2, 2)
        fair.append({"method": "1-year middle", "value": v, "upside_pct": round((v / price - 1) * 100, 1),
                     "how": f"Middle of the last year's range (Rs {lo52:.2f} – {hi52:.2f}); where the price has spent the year on average."})
    fair_mid = round(stats.median([x["value"] for x in fair]), 2) if fair else None

    expected = {
        "dividend_yield_pct": div_yield,
        "earnings_growth_pct": eps_g,
        "rough_yearly_return_pct": round((div_yield or 0) + max(min(eps_g or 0, 30), -30) * 0.5, 1) if (div_yield or eps_g) else None,
        "next_week_range": ({"low": round(price * (1 - week_sd), 2), "high": round(price * (1 + week_sd), 2),
                             "pct": round(week_sd * 100, 1)} if week_sd and price else None),
        "note": "Rough guides from past behaviour and dividends/earnings growth - not a promise.",
    }

    # insiders & dividends from announcements
    anns = quote.get("announcements") or []
    insider_kw = ("director", "disclosure of interest", "buy-back", "buyback", "buy back", "substantial", "sponsor", "transfer of shares")
    insiders = [a for a in anns if any(k in a["title"].lower() for k in insider_kw)]
    div_ann = [a for a in anns if "dividend" in a["title"].lower() or "bonus" in a["title"].lower()]

    sector_news = None
    if brief:
        for v in (brief.get("ai_view") or {}).get("sector_views", []):
            if v.get("sector", "").lower() == (sec_name or "").lower():
                sector_news = v
    # model score (learned weights) for this stock
    model = _model_view(sym, sec_code, model_weights) if model_weights else None

    ratios = _ratio_cards(price, pe, sec_pe, eps_ttm, eps_g, peg, gpm, npm, div_yield, sec_dy, payout,
                          sales_g, profit_g, mcap, ff_pct, vol_ann, beta, pos52, quote)

    return {
        "symbol": sym, "price": price, "sector": sec_name, "about": f.get("about"),
        "ratios": ratios,
        "financials": {"annual": f["annual"], "quarterly": f["quarterly"], "ratios": f["ratios"]},
        "sector_info": {"name": sec_name, "median_pe": sec_pe, "median_div_yield": sec_dy, "peers": peer_list,
                        "performance": sector_perf, "news": sector_news, "count": int(len(peers))},
        "dividends": {"yield_pct": div_yield, "per_share_year": dps, "payout_pct": payout,
                      "sector_median_yield": sec_dy, "announcements": div_ann[:6]},
        "insiders": {"filings": insiders[:8],
                     "comment": ("Recent director / owner filings found - open the PDFs to see whether insiders bought or sold. "
                                 "A share buy-back usually means the company thinks its share is cheap.") if insiders else
                                "No director or owner share-dealing filings in the recent announcements."},
        "interest_rate": rate_effect(sec_name, rate, div_yield),
        "valuation": {"estimates": fair, "fair_value_mid": fair_mid,
                      "upside_pct": round((fair_mid / price - 1) * 100, 1) if fair_mid and price else None},
        "expected": expected,
        "risk": {"volatility_pct": vol_ann, "beta": beta, "pos_52w_pct": pos52, "high_52w": hi52, "low_52w": lo52},
        "model": model,
        "as_of": db.latest_date(),
    }


def _sector_perf(sec_code):
    if not sec_code:
        return None
    con = db.connect()
    d = pd.read_sql("SELECT date, symbol, close FROM prices WHERE sector=? AND date >= date((SELECT MAX(date) FROM prices), '-120 day')",
                    con, params=(sec_code,))
    if d.empty:
        return None
    w = d.pivot_table(index="date", columns="symbol", values="close").sort_index()
    w = w.loc[:, w.notna().sum() > 40]
    if w.empty or len(w) < 22:
        return None
    r1 = (w.iloc[-1] / w.iloc[-22] - 1) * 100
    r3 = (w.iloc[-1] / w.iloc[min(len(w) - 1, 63) * -1] - 1) * 100
    up = (w.iloc[-1] > w.rolling(50).mean().iloc[-1]).mean() * 100
    return {"ret_1m": round(float(r1.median()), 2), "ret_3m": round(float(r3.median()), 2),
            "pct_uptrend": round(float(up)), "stocks": int(w.shape[1])}


def _beta(sym, c):
    """How much the stock moves vs the average PSX share (1 = same, >1 = swings more)."""
    try:
        con = db.connect()
        m = pd.read_sql("SELECT date, symbol, close FROM prices WHERE date >= date((SELECT MAX(date) FROM prices), '-380 day') AND volume > 100000", con)
        w = m.pivot_table(index="date", columns="symbol", values="close").sort_index()
        mk = w.pct_change(fill_method=None).clip(-0.11, 0.11).median(axis=1)
        s = c.copy(); s.index = s.index.strftime("%Y-%m-%d")
        sr = s.pct_change().reindex(mk.index)
        both = pd.concat([sr, mk], axis=1).dropna()
        if len(both) < 60:
            return None
        return round(float(both.cov().iloc[0, 1] / both.iloc[:, 1].var()), 2)
    except Exception:
        return None


def _model_view(sym, sec_code, weights):
    """The learned model's own factor reading for this stock (same factors as the daily picks)."""
    from .factors import FACTOR_INFO
    from .learn import PLAIN
    from .indicators import rsi
    c = db.history(sym)["close"]
    c = c[c > 0]
    if len(c) < 60:
        return None
    s20, s50 = c.rolling(20).mean(), c.rolling(50).mean()
    f = {
        "trend": int(np.sign(s20.iloc[-1] - s50.iloc[-1])),
        "rsi": int((rsi(c, 14).iloc[-1] < 30)) - int((rsi(c, 14).iloc[-1] > 70)),
        "mom20": int(c.iloc[-1] / c.iloc[-21] - 1 > 0.05) - int(c.iloc[-1] / c.iloc[-21] - 1 < -0.05),
        "rev5": int(c.iloc[-1] / c.iloc[-6] - 1 < -0.05) - int(c.iloc[-1] / c.iloc[-6] - 1 > 0.05),
        "high52": int(c.iloc[-1] >= c.tail(250).max() * 0.97) - int(c.iloc[-1] <= c.tail(250).min() * 1.03),
    }
    score = round(sum(weights.get(k, 0) * v for k, v in f.items()), 2)
    signs = [{"sign": PLAIN[k][0 if v > 0 else 1], "points": round(weights.get(k, 0) * v, 2)}
             for k, v in f.items() if v and weights.get(k)]
    return {"score": score, "signs": signs,
            "verdict": "strong" if score >= 2.5 else "positive" if score > 0 else "negative" if score < 0 else "neutral"}


def _ratio_cards(price, pe, sec_pe, eps, eps_g, peg, gpm, npm, dy, sec_dy, payout, sales_g, profit_g,
                 mcap, ff, vol, beta, pos52, quote):
    """Each ratio with value + a one-line verdict about THIS stock (shown next to the glossary)."""
    R = []

    def add(key, label, value, display, verdict, tone):
        R.append({"key": key, "label": label, "value": value, "display": display, "verdict": verdict, "tone": tone})

    if pe:
        if sec_pe:
            cmp_ = "cheaper than" if pe < sec_pe * 0.9 else "more expensive than" if pe > sec_pe * 1.1 else "about the same as"
            add("pe", "P/E ratio", pe, f"{pe:.1f}", f"{pe:.1f} vs sector {sec_pe:.1f} — {cmp_} its peers.",
                "+" if pe < sec_pe * 0.9 else "-" if pe > sec_pe * 1.1 else "0")
        else:
            add("pe", "P/E ratio", pe, f"{pe:.1f}", "Low (cheap)" if pe < 8 else "High (expensive)" if pe > 18 else "Moderate", "+" if pe < 8 else "-" if pe > 18 else "0")
    if eps:
        add("eps", "EPS (profit per share)", eps, f"Rs {eps:.2f}", f"Each share earned about Rs {eps:.2f} over the last 12 months.", "+" if eps > 0 else "-")
    if eps_g is not None:
        add("eps_growth", "EPS growth", eps_g, f"{eps_g:+.1f}%",
            "Profit per share grew strongly last year." if eps_g > 15 else "Profit per share grew." if eps_g > 0 else "Profit per share fell last year.",
            "+" if eps_g > 0 else "-")
    if peg is not None:
        add("peg", "PEG ratio", peg, f"{peg:.2f}",
            "Below 1: price looks low for its growth." if 0 < peg < 1 else "Negative: earnings fell, so PEG is not meaningful." if peg < 0 else "Above 1: price is rich for its growth.",
            "+" if 0 < peg < 1 else "0" if peg < 0 else "-")
    if dy is not None:
        add("div_yield", "Dividend yield", dy, f"{dy:.1f}%",
            (f"Pays {dy:.1f}% a year in dividends" + (f" vs sector {sec_dy:.1f}%." if sec_dy else ".")) if dy > 0 else "No recent cash dividend.",
            "+" if sec_dy and dy > sec_dy else "0" if dy > 0 else "-")
    if payout is not None:
        add("payout", "Payout ratio", payout, f"{payout:.0f}%",
            "Pays out more than it earns — may not last." if payout > 100 else "Shares a big part of profit as dividends." if payout > 50 else "Keeps most profit to grow the business.",
            "-" if payout > 100 else "0")
    if gpm is not None:
        add("gross_margin", "Gross profit margin", gpm, f"{gpm:.1f}%", f"Keeps Rs {gpm:.0f} of every Rs 100 of sales after direct costs.", "+" if gpm > 30 else "0")
    if npm is not None:
        add("net_margin", "Net profit margin", npm, f"{npm:.1f}%", f"Final profit is Rs {npm:.0f} for every Rs 100 of sales.", "+" if npm > 15 else "0" if npm > 0 else "-")
    if sales_g is not None:
        add("sales_growth", "Sales growth (yearly)", sales_g, f"{sales_g:+.1f}%", "Sales grew last year." if sales_g > 0 else "Sales fell last year.", "+" if sales_g > 0 else "-")
    if profit_g is not None:
        add("profit_growth", "Profit growth (yearly)", profit_g, f"{profit_g:+.1f}%", "Profit grew last year." if profit_g > 0 else "Profit fell last year.", "+" if profit_g > 0 else "-")
    if mcap:
        size = "large" if mcap > 1e11 else "mid-size" if mcap > 1e10 else "small"
        add("market_cap", "Market cap", mcap, f"Rs {mcap / 1e9:,.1f} bn", f"A {size} company on PSX.", "0")
    if ff:
        add("free_float", "Free float", ff, f"{ff:.0f}%", "Few shares trade freely — price can jump on small orders." if ff < 15 else "Plenty of shares trade freely.", "-" if ff < 15 else "0")
    if vol:
        add("volatility", "Volatility (yearly)", vol, f"{vol:.0f}%", "Price swings a lot." if vol > 45 else "Normal price swings." if vol > 25 else "Calm, steady price.", "-" if vol > 45 else "0")
    if beta is not None:
        add("beta", "Beta", beta, f"{beta:.2f}", "Moves more than the average share." if beta > 1.2 else "Moves less than the average share." if beta < 0.8 else "Moves like the average share.", "0")
    if pos52 is not None:
        add("pos_52w", "Position in 1-year range", pos52, f"{pos52}%",
            "Near its 1-year high." if pos52 > 85 else "Near its 1-year low." if pos52 < 15 else "In the middle of its 1-year range.", "0")
    return R
