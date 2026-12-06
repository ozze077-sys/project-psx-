"""Hutz Terminal - backend API server (FastAPI) + web frontend, on the local machine.

    python main.py ui        ->  http://127.0.0.1:8000        (dashboard)
                                 http://127.0.0.1:8000/docs   (live API documentation)

The frontend (web/app.html) talks to this backend through the JSON API below and listens to
/api/events (server-sent events), so it updates by itself when a new report is generated.
"""
import asyncio
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

import pandas as pd
from fastapi import Body, FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, ORJSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)  # reports/, model/, .cache/ are relative to the project folder

from psx_bot.config import OVERRIDES, load_cfg, save_overrides  # noqa: E402
from psx_bot.secrets import load_env  # noqa: E402

load_env()
for _k in ("GEMINI_API_KEY", "GROQ_API_KEY"):  # Windows user variables -> this process
    if not os.getenv(_k):
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as _key:
                os.environ[_k] = winreg.QueryValueEx(_key, _k)[0]
        except OSError:
            pass

import server as reports  # noqa: E402  report helpers + auto-updater (shared with the old dashboard)
from psx_bot.broker_akd import market_open  # noqa: E402
from psx_bot.plain import explain, translate  # noqa: E402
from psx_bot.strategy import analyse  # noqa: E402

app = FastAPI(title="Hutz Terminal API", version="3.0", default_response_class=ORJSONResponse,
              description="Backend for the Hutz Terminal dashboard. All data is live from PSX + the model.")
app.add_middleware(GZipMiddleware, minimum_size=1000)   # compress big JSON (charts, watchlist)
app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
DIST = ROOT / "frontend" / "dist"                        # built React app (npm run build)
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

_brief_lock = threading.Lock()
_mkt = {"t": 0, "df": None}


def market():
    """All PSX daily closing data, cached for 30 minutes."""
    if _mkt["df"] is None or time.time() - _mkt["t"] > 1800:
        from psx_bot.data import load_market
        _mkt["df"], _mkt["t"] = load_market(), time.time()
    return _mkt["df"]


def history(sym):
    """One stock's full history straight from SQLite (indexed query, no full-market load)."""
    from psx_bot import db
    h = db.history(sym)
    return h[h["close"] > 0]


def quote(sym, max_age_min=15, force=False):
    """Company-page data (price, P/E, YTD, announcements) from the SQLite cache; fetched from PSX
    only when older than max_age_min (or force=True)."""
    from psx_bot import db
    from psx_bot.data import get_quote
    if not force:
        q = db.quote_get(sym, max_age_min)
        if q:
            return q
    try:
        q = get_quote(sym)
        q.pop("raw", None)
        db.quote_put(sym, q)
        return db.quote_get(sym, None)
    except Exception:
        q = db.quote_get(sym, None)  # PSX unreachable -> use the last saved copy, however old
        if q:
            q["stale"] = True
            return q
        h = history(sym)
        return {"price": float(h["close"].iloc[-1]) if len(h) else None, "pe": None, "announcements": []}


def _refresher():
    """Keep watchlist + holdings quotes fresh in SQLite.
    Market hours: every 2 min (live.psx_every_s) - but stocks Trade Cast already streams live are skipped,
    and requests are spaced 1 s apart so the public PSX site is not hammered. Outside hours: every 2 h."""
    while True:
        every = 7200
        try:
            cfg = load_cfg()
            syms = list(dict.fromkeys(list((cfg.get("positions") or {}).keys()) + cfg["watchlist"]))
            is_open = market_open()
            if is_open:
                every = max(60, int((cfg.get("live") or {}).get("psx_every_s", 120)))
                try:
                    from psx_bot import bots
                    streamed = {r["symbol"] for r in bots.live(max_age_s=120)}
                except Exception:
                    streamed = set()
                for sym in syms:
                    if sym not in streamed:
                        quote(sym, max_age_min=max(1, every // 60 - 1) if every >= 120 else 0, force=every < 120)
                        time.sleep(1)
            else:
                for sym in syms:
                    quote(sym, max_age_min=14)
            _watch_cache["t"] = 0  # next watchlist view rebuilds from the fresh quotes
        except Exception as e:
            print("refresher:", e)
        time.sleep(every)


def clean(o):
    """Make anything JSON-safe (NaN -> None, numpy -> python, dates -> str)."""
    return json.loads(json.dumps(o, default=str).replace("NaN", "null"))


@app.on_event("startup")
def _start_auto_updater():
    threading.Thread(target=market, daemon=True, name="preload-market").start()  # warm the price cache
    from psx_bot import bots
    bots.start_all()   # tradecast / market / ai / report bots (replace the old updater + refresher threads)


# ------------------------------------------------------------------ pages
@app.get("/", include_in_schema=False)
def index():
    """React app if it has been built, otherwise the plain HTML dashboard."""
    if (DIST / "index.html").exists():
        return FileResponse(DIST / "index.html")
    return FileResponse(ROOT / "web" / "app.html")


@app.get("/classic", include_in_schema=False)
def classic():
    return FileResponse(ROOT / "web" / "app.html")


# ------------------------------------------------------------------ status / live events
@app.get("/api/status")
def status():
    cfg = load_cfg()
    dates = reports.evening_dates()
    from psx_bot.market_hours import session as _sess
    return {"market_open": market_open(), "session": _sess(), "dry_run": cfg["risk"]["dry_run"],
            "max_order": cfg["risk"]["max_order_value_pkr"], "holdings": len(cfg.get("positions") or {}),
            "latest_report": dates[0] if dates else None,
            "next_trading_day": reports._next_trading_day(dates[0]) if dates else None,
            "auto": {**reports.AUTO, "auto_at": cfg["brief"].get("dashboard_refresh_at", "00:00")},
            "brief_running": _brief_lock.locked(), "server_time": dt.datetime.now().isoformat(timespec="seconds")}


SERVER_ID = str(int(time.time()))          # changes on every server start
CLIENTS = {"last_seen": 0.0, "saved": 0.0}  # when an open dashboard tab last talked to us
TAB_FILE = ROOT / "data" / "last_tab_seen.txt"  # survives restarts, so a restart never opens a second tab


def _tab_seen():
    CLIENTS["last_seen"] = time.time()
    if time.time() - CLIENTS["saved"] > 60:      # write at most once a minute
        CLIENTS["saved"] = time.time()
        try:
            TAB_FILE.parent.mkdir(parents=True, exist_ok=True)
            TAB_FILE.write_text(str(int(time.time())))
        except OSError:
            pass


def build_id():
    """Changes whenever the React app is rebuilt (npm run build), so open tabs know to reload."""
    f = DIST / "index.html"
    return str(int(f.stat().st_mtime)) if f.exists() else "html"


@app.get("/api/events")
async def events():
    """Server-sent events: pushes the status every 5 s so the page can refresh itself; also tells open
    tabs when the app was rebuilt or the server restarted, so the SAME tab reloads (no new tabs)."""
    async def gen():
        last = None
        while True:
            _tab_seen()
            s = await asyncio.to_thread(status)
            key = json.dumps([s["latest_report"], s["auto"]["running"], s["auto"]["last_run"], s["brief_running"]])
            yield f"data: {json.dumps({**s, 'changed': key != last, 'build': build_id(), 'server_id': SERVER_ID})}\n\n"
            last = key
            await asyncio.sleep(5)
    return StreamingResponse(gen(), media_type="text/event-stream")


# ------------------------------------------------------------------ morning brief
@app.get("/api/brief")
def get_brief():
    from psx_bot.brief import latest_brief
    b = latest_brief() or {}
    for e in b.get("plan", []):
        explain(e)
    return clean(b)


@app.post("/api/brief/run")
def run_brief():
    from psx_bot.brief import run_brief as rb
    if not _brief_lock.acquire(blocking=False):
        raise HTTPException(409, "The brief is already running - please wait.")
    try:
        rb(load_cfg())
    finally:
        _brief_lock.release()
    return get_brief()


# ------------------------------------------------------------------ daily model report
@app.get("/api/report/dates")
def report_dates():
    return [{"date": d, "picks_for": reports._next_trading_day(d)} for d in reports.evening_dates()]


@app.get("/api/report")
def get_report(date: str | None = None):
    return clean(reports.evening_report(date) or {})


@app.post("/api/report/run")
def run_report():
    rep = reports.run_evening("button")
    if rep.get("error"):
        raise HTTPException(409 if "already" in rep["error"] else 500, rep["error"])
    return clean(rep)


@app.get("/api/model")
def model():
    from psx_bot.learn import PLAIN, load_state
    w = load_state()["weights"]
    return [{"factor": k, "points": v, "sign": PLAIN[k][0] if v >= 0 else PLAIN[k][1]}
            for k, v in sorted(w.items(), key=lambda kv: -abs(kv[1]))]


@app.get("/api/model/validation")
def model_validation(refresh: bool = False):
    """Rolling out-of-sample test of the model, after real PSX charges (cached once a day)."""
    from psx_bot.learn import validation
    return clean(validation(refresh))


@app.get("/api/breakouts")
def breakouts_view(refresh: bool = False):
    """20-day breakout screener: closed above the last 20 days' high, on high volume, with a steady 60-day record."""
    from psx_bot.learn import breakouts
    return clean(breakouts(refresh))


# ------------------------------------------------------------------ portfolio & stocks
@app.get("/api/portfolio")
def portfolio():
    cfg = load_cfg()
    rows = []
    for sym, p in (cfg.get("positions") or {}).items():
        h = history(sym)
        if h.empty:
            rows.append({"symbol": sym, "qty": p["qty"]})
            continue
        px = float(h["close"].iloc[-1])
        sig = analyse(sym, h[["close", "volume"]], {"price": px, "pe": None}, cfg)
        cost = p.get("avg_cost")
        rows.append({"symbol": sym, "qty": p["qty"], "price": px, "value": round(px * p["qty"], 2),
                     "avg_cost": cost, "profit_pct": round((px / cost - 1) * 100, 2) if cost else None,
                     "signal": sig.action, "score": sig.score,
                     "simple": [translate(x)[0] for x in sig.reasons[:3]]})
    from psx_bot import db
    return clean({"as_of": db.latest_date(), "total": sum(r.get("value", 0) for r in rows),
                  "rows": rows})


@app.get("/api/stock/{sym}")
def stock(sym: str, days: int = 180):
    sym = sym.upper()
    cfg = load_cfg()
    h = history(sym)
    if h.empty:
        raise HTTPException(404, f"No PSX data for {sym}")
    q = quote(sym)
    if not q.get("price"):
        q["price"] = float(h["close"].iloc[-1])
    sig = analyse(sym, h[["close", "volume"]], q, cfg)
    e = explain({"action": sig.action, "reasons": sig.reasons})
    c = h["close"]
    ch = pd.DataFrame({"close": c, "sma20": c.rolling(20).mean(), "sma50": c.rolling(50).mean()}).tail(days)
    return clean({"symbol": sym, "price": q.get("price"), "pe": q.get("pe"), "change_1y_pct": q.get("change_1y_pct"),
                  "signal": sig.action, "score": sig.score, "summary": e["plain_summary"],
                  "reasons": e["plain_reasons"], "technical": sig.reasons,
                  "announcements": q.get("announcements", [])[:8],
                  "chart": [{"date": str(i.date()), **{k: (None if pd.isna(v) else round(float(v), 2)) for k, v in r.items()}}
                            for i, r in ch.iterrows()]})


@app.get("/api/stock/{sym}/candles")
def candles(sym: str, days: int = 260):
    """OHLC candles + volume + 20/50-day averages + RSI + BUY/SELL markers for the TradingView chart."""
    from psx_bot.indicators import rsi
    h = history(sym.upper())
    if h.empty:
        raise HTTPException(404, f"No PSX data for {sym}")
    h = h[(h["open"] > 0) & (h["high"] > 0)]
    c = h["close"]
    s20, s50, r = c.rolling(20).mean(), c.rolling(50).mean(), rsi(c, 14)
    up = s20 > s50
    cross = up.astype(int).diff()
    t = h.tail(days)
    ts = [str(i.date()) for i in t.index]
    line = lambda ser: [{"time": d, "value": round(float(v), 2)} for d, v in zip(ts, ser.loc[t.index]) if v == v]
    markers = []
    for d in t.index:
        if cross.loc[d] == 1:
            markers.append({"time": str(d.date()), "position": "belowBar", "shape": "arrowUp", "kind": "buy",
                            "text": "BUY: started rising"})
        elif cross.loc[d] == -1:
            markers.append({"time": str(d.date()), "position": "aboveBar", "shape": "arrowDown", "kind": "sell",
                            "text": "SELL: started falling"})
    return {"symbol": sym.upper(),
            "candles": [{"time": d, "open": o, "high": hi, "low": lo, "close": cl}
                        for d, o, hi, lo, cl in zip(ts, t["open"], t["high"], t["low"], t["close"])],
            "volume": [{"time": d, "value": float(v), "up": bool(cl >= o)} for d, v, o, cl in zip(ts, t["volume"], t["open"], t["close"])],
            "sma20": line(s20), "sma50": line(s50), "rsi": line(r), "markers": markers}


@app.get("/api/stock/{sym}/analysis")
def stock_analysis(sym: str):
    """Deep analysis: ratios with plain verdicts, sector & peers, dividends, insiders, interest-rate effect,
    fair-value estimates, expected return, risk and the learned model's view."""
    from psx_bot.analysis import analyse_stock
    from psx_bot.brief import latest_brief
    from psx_bot.learn import load_state
    sym = sym.upper()
    q = quote(sym)
    if not q.get("price"):
        h = history(sym)
        if h.empty:
            raise HTTPException(404, f"No PSX data for {sym}")
        q["price"] = float(h["close"].iloc[-1])
    q["symbol"] = sym
    return clean(analyse_stock(sym, q, load_cfg(), load_state().get("weights"), latest_brief()))


@app.post("/api/stock/{sym}/ai-analysis")
def stock_ai_analysis(sym: str, fresh: bool = False):
    """AI analyst write-up in simple words (Groq, Gemini fallback) from the deep analysis; cached per day."""
    from psx_bot import db
    from psx_bot.ai_advisor import _gemini, _groq
    sym = sym.upper()
    if not fresh:
        hit = db.ai_get(sym, "analyst")
        if hit:
            return hit
    a = stock_analysis(sym)
    facts = {k: a[k] for k in ("symbol", "price", "sector", "ratios", "dividends", "insiders", "interest_rate",
                               "valuation", "expected", "risk", "model")}
    facts["sector_info"] = {k: a["sector_info"][k] for k in ("name", "median_pe", "median_div_yield", "performance", "news", "peers")}
    prompt = ("You are a friendly PSX (Pakistan Stock Exchange) analyst writing for a beginner investor. Using ONLY the "
              "facts below (no invented numbers or news), write a clear analysis in simple English. Reply as JSON: "
              '{"headline": "one sentence", "verdict": "BUY|HOLD|SELL", "confidence": 0-100, '
              '"strengths": ["..."], "weaknesses": ["..."], "sector_view": "2 sentences", '
              '"dividend_view": "1-2 sentences", "rate_view": "1-2 sentences", "price_view": "2 sentences on fair value and expected price", '
              '"what_to_watch": ["..."], "bottom_line": "2 simple sentences"}\n\n' + json.dumps(facts, default=str))
    out = _groq(prompt)
    if not out or not out.get("headline"):
        out = _gemini(prompt, load_cfg())
    if not out or not out.get("headline"):
        raise HTTPException(503, "AI not available right now (check GROQ_API_KEY / GEMINI_API_KEY).")
    db.ai_put(sym, "analyst", out)
    return out


@app.get("/api/bots")
def bots_status(since_event: int = 0):
    from psx_bot import bots
    from psx_bot.market_hours import session
    return {"bots": list(bots.STATUS.values()), "tasks": bots.list_tasks(25),
            "events": bots.events(150, since_event), "session": session(),
            "orders": bots.orders_today(), "reports": bots.session_reports(3)}


@app.get("/api/research")
def research_view():
    """Research team: latest 2-part digest, video library with AI notes, research bot status."""
    from psx_bot import bots, research
    return clean({"digest": research.latest_digest(), "videos": research.videos(80),
                  "guides": {"tradecast": research.latest_guide("tradecast")},
                  "bots": [{**b, "paused": b["name"] in bots.paused_bots()} for b in bots.STATUS.values() if b.get("team") == "research"],
                  "events": [e for e in bots.events(200) if e["bot"] in ("scout", "reader", "editor", "planner", "supervisor")][:60],
                  "quality": {**research.reviews(25), "ready": bool(__import__("psx_bot.ai_pool", fromlist=["_key"])._key("gemini5"))}})


RESEARCH_BOTS = ("scout", "reader", "editor", "planner", "supervisor")


@app.post("/api/bots/pause")
def bots_pause(body: dict = Body(...)):
    """Pause / resume R&D bots: {"bot": "research" (whole team) or one name, "paused": true|false}.
    A bot finishes the step it is on (the reader stops after the current video), then takes no new work."""
    from psx_bot import bots
    name = str(body.get("bot", "")).lower()
    names = list(RESEARCH_BOTS) if name == "research" else [name] if name in RESEARCH_BOTS else []
    if not names:
        raise HTTPException(400, "Only R&D bots can be paused here: research, " + ", ".join(RESEARCH_BOTS))
    bots.set_paused(names, bool(body.get("paused", True)))
    return {"paused": sorted(bots.paused_bots())}


@app.get("/api/plans")
def plans_view():
    """R&D -> plan: suggestions tied to a bot + task, waiting for the master's approval."""
    from psx_bot import planner
    return clean(planner.view())


@app.post("/api/plans/{pid}")
def plans_decide(pid: int, body: dict = Body(...)):
    """Master's decision on a suggestion: approved / rejected / done / waiting (nothing is applied automatically)."""
    from psx_bot import planner, bots
    try:
        ok = planner.decide(pid, body.get("status"), body.get("note"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "suggestion not found")
    bots.log("planner", f"master marked suggestion #{pid} as {body.get('status')}", "ok")
    return {"ok": True}


@app.get("/api/ai-pool")
def ai_pool_status():
    """Free AI providers: which have keys, calls today, paused ones, last model / error (key values never returned)."""
    from psx_bot import ai_pool
    return ai_pool.status()


@app.get("/api/ai-rack")
def ai_rack():
    """Key rack: per API key - today's calls / tokens / limit hits, live limits, 7-day history (no key values)."""
    from psx_bot import ai_pool
    return ai_pool.rack()


@app.post("/api/ai-pool/key")
def ai_pool_key(body: dict = Body(...)):
    """Save (or clear) a provider key as a Windows user environment variable, then test it."""
    from psx_bot import ai_pool
    pid = body.get("provider")
    if pid not in ai_pool.PROVIDERS:
        raise HTTPException(400, "unknown provider")
    ai_pool.set_key(pid, (body.get("key") or "").strip())
    return ai_pool.test(pid) if body.get("key") else {"ok": True, "message": "key removed"}


@app.post("/api/ai-pool/test")
def ai_pool_test(body: dict = Body(...)):
    from psx_bot import ai_pool
    return ai_pool.test(body.get("provider"))


@app.get("/api/market-session")
def market_session():
    """PSX session right now (official timetable): state, countdown, today's phases."""
    from psx_bot.market_hours import session
    return session()


@app.get("/api/live")
def live_prices():
    """Live prices read from Trade Cast's real-time watch tables by the Trade Cast bot (every 60 s in trading hours)."""
    from psx_bot import bots
    rows = bots.live()
    newest = max((r["updated_at"] for r in rows), default=None)
    return {"source": "Trade Cast (live feed)", "updated_at": newest, "prices": rows}


TASK_KINDS = {"scout": {"scout"}, "reader": {"read"}, "editor": {"digest"}, "planner": {"plan"}, "supervisor": {"check"},
              "tradecast": {"start", "balance", "order", "log", "logout", "live", "report"}, "market": {"refresh"},
              "ai": {"warm"}, "report": {"run"}}


@app.post("/api/tasks")
def new_task(body: dict = Body(...)):
    """Queue a task for a bot. Real orders need send=true AND confirm='YES' (typed by the user)."""
    from psx_bot import bots
    bot, kind, p = body.get("bot"), body.get("kind"), body.get("payload") or {}
    if kind not in TASK_KINDS.get(bot, set()):
        raise HTTPException(400, f"Unknown task {bot}/{kind}")
    if kind == "order":
        for k in ("side", "symbol", "qty", "price"):
            if not p.get(k):
                raise HTTPException(400, f"Order needs {k}")
        if str(p["side"]).upper() not in ("BUY", "SELL") or int(p["qty"]) <= 0 or float(p["price"]) <= 0:
            raise HTTPException(400, "Bad side / qty / price")
        if p.get("send") and p.get("confirm") != "YES":
            raise HTTPException(400, "Real orders need confirm = YES")
    tid = bots.add_task(bot, kind, p)
    return {"id": tid, "queued": True}


@app.get("/api/db")
def db_stats():
    from psx_bot import db
    return db.stats()


_watch_cache = {"t": 0, "data": None}


@app.get("/api/watchlist")
def watchlist(days: int = 120, refresh: bool = False):
    """All watchlist stocks at once: signal, technical + fundamental numbers, mini chart (cached 10 min)."""
    if not refresh and _watch_cache["data"] and time.time() - _watch_cache["t"] < 600:
        return _watch_cache["data"]
    from concurrent.futures import ThreadPoolExecutor
    from psx_bot.indicators import rsi
    cfg = load_cfg()

    def one(sym):
        h = history(sym)
        if h.empty:
            return {"symbol": sym, "error": "no PSX data"}
        # use the saved copy from SQLite whatever its age (the background refresher keeps it fresh);
        # only the Refresh button forces a new fetch from PSX
        q = quote(sym, max_age_min=None, force=refresh)
        if not q.get("price"):
            q["price"] = float(h["close"].iloc[-1])
        c = h["close"]
        sig = analyse(sym, h[["close", "volume"]], q, cfg)
        e = explain({"action": sig.action, "reasons": sig.reasons})
        sma20, sma50 = c.rolling(20).mean(), c.rolling(50).mean()
        ch = pd.DataFrame({"close": c, "sma20": sma20, "sma50": sma50}).tail(days)
        return {"symbol": sym, "price": q["price"], "signal": sig.action, "score": sig.score,
                "summary": e["plain_summary"], "reasons": e["plain_reasons"], "technical": sig.reasons,
                "pe": q.get("pe"), "ytd_pct": q.get("ytd_pct"), "change_1y_pct": q.get("change_1y_pct"),
                "range_52w": (q.get("range_52w") or "").replace("—", "-").replace("�", "-"),
                "rsi": round(float(rsi(c, cfg["strategy"]["rsi_period"]).iloc[-1]), 1),
                "trend": "Up" if sma20.iloc[-1] > sma50.iloc[-1] else "Down",
                "held": sym in (cfg.get("positions") or {}),
                "chart": [{"date": str(i.date()), **{k: (None if pd.isna(v) else round(float(v), 2)) for k, v in r.items()}}
                          for i, r in ch.iterrows()]}

    syms = list(dict.fromkeys(cfg["watchlist"]))
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(one, syms))
    order = {"BUY": 0, "SELL": 1, "HOLD": 2}
    out.sort(key=lambda r: (order.get(r.get("signal"), 3), -(r.get("score") or 0)))
    from psx_bot import db
    res = clean({"as_of": db.latest_date(), "stocks": out,
                 "fetched_at": dt.datetime.now().isoformat(timespec="seconds")})
    _watch_cache.update(t=time.time(), data=res)
    return res


@app.post("/api/stock/{sym}/review")
def stock_review(sym: str, fresh: bool = False):
    """Groq + Gemini in parallel; cached per stock per day (fresh=true asks again)."""
    from psx_bot.ai_advisor import review
    sym = sym.upper()
    h = history(sym)
    q = quote(sym)
    if not q.get("price"):
        q["price"] = float(h["close"].iloc[-1])
    sig = analyse(sym, h[["close", "volume"]], q, load_cfg())
    out = dict(review(sig, q, h[["close", "volume"]], load_cfg(), use_cache=not fresh)
               or {"verdict": "?", "summary": "No AI key set (GROQ_API_KEY / GEMINI_API_KEY)"})
    try:                                        # YouTube talk about this stock, weighted by channel credibility (shown separately)
        from psx_bot.research import buzz
        out["youtube_buzz"] = buzz(sym)
    except Exception:
        out["youtube_buzz"] = None
    return clean(out)


@app.get("/api/stock/{sym}/owner")
def owner_view(sym: str):
    """Owner's view (Abdul Rehman Najam style) from the company's annual report - every number checked on its page."""
    from psx_bot import owner
    v = owner.view(sym)
    if v.get("status") == "ready":
        try:                                    # bear / base / bull forward EPS -> value range and the ARN-style call
            a = stock_analysis(sym)
            v["scenarios"] = owner.scenarios(v["metrics"], a.get("financials"), a.get("price"),
                                             (a.get("sector_info") or {}).get("median_pe"))
        except Exception as e:
            v["scenarios"] = {"ok": False, "why": f"Couldn't project: {e}"}
    return clean(v)


@app.post("/api/stock/{sym}/owner")
def owner_build(sym: str):
    """Read the latest annual report now (about 1-2 minutes, analysis key)."""
    from psx_bot import owner
    return clean(owner.start(sym))


# ------------------------------------------------------------------ track record
@app.get("/api/track-record")
def track_record():
    rows = []
    for d in reports.evening_dates():
        rep = reports.evening_report(d)
        for made, rs in (rep.get("final") or {}).items():
            for r in rs or []:
                if r.get("correct") is not None:
                    rows.append({"made_on": made, "symbol": r["symbol"], "action": r["action"],
                                 "return_pct": r.get("return_%"), "excess_pct": r.get("excess_%"), "correct": r["correct"]})
    bt = sorted((ROOT / "reports").glob("backtest_*.json"))
    b = json.loads(bt[-1].read_text()) if bt else {}
    return clean({"picks": rows, "backtest": {k: b.get(k) for k in ("test_period_start", "old_rules_on_test", "learned_on_test")}})


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings():
    cfg = load_cfg()
    return {"max_order_value_pkr": cfg["risk"]["max_order_value_pkr"],
            "max_new_buys": cfg["brief"].get("max_new_buys", 3),
            "dashboard_refresh_at": cfg["brief"].get("dashboard_refresh_at", "00:00"),
            "watchlist": cfg["watchlist"],
            "policy_rate": (cfg.get("macro") or {}).get("policy_rate"),
            "positions": [{"symbol": s, "qty": p["qty"], "avg_cost": p.get("avg_cost")}
                          for s, p in (cfg.get("positions") or {}).items()]}


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    import yaml
    save_overrides({"risk": {"max_order_value_pkr": int(body["max_order_value_pkr"])},
                    "brief": {"max_new_buys": int(body["max_new_buys"]),
                              "dashboard_refresh_at": str(body["dashboard_refresh_at"]).strip()},
                    "watchlist": [w.strip().upper() for w in body["watchlist"] if w.strip()],
                    "macro": {"policy_rate": float(body["policy_rate"]) if body.get("policy_rate") not in (None, "") else None}})
    cur = yaml.safe_load(OVERRIDES.read_text(encoding="utf-8")) or {}
    cur["positions"] = {p["symbol"].strip().upper(): {"qty": int(p["qty"] or 0),
                                                       "avg_cost": float(p["avg_cost"]) if p.get("avg_cost") not in (None, "") else None}
                        for p in body["positions"] if str(p.get("symbol", "")).strip()}
    OVERRIDES.write_text(yaml.safe_dump(cur, sort_keys=False), encoding="utf-8")
    return get_settings()


def run(port=8000):
    import uvicorn
    import webbrowser

    def open_if_no_tab():
        # ONE tab only. An open tab reconnects by itself after a restart (it may be slow if the browser put it
        # to sleep). So a new tab is opened only if NO dashboard tab has been seen in the last 12 hours
        # (e.g. the first start of the day) and none reconnects within 60 s.
        try:
            seen = float(TAB_FILE.read_text().strip())
        except (OSError, ValueError):
            seen = 0.0
        if os.getenv("HUTZ_NO_BROWSER") or time.time() - seen < 12 * 3600:
            return
        time.sleep(60)
        if time.time() - CLIENTS["last_seen"] > 59:
            webbrowser.open(f"http://127.0.0.1:{port}")
    threading.Thread(target=open_if_no_tab, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    run()
